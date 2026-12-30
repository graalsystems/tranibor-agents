# SPDX-License-Identifier: Apache-2.0
"""The writes of stage 4 and the Teams message of stage 5, over Graph with the person's token.

Every write is declared `human_approval: true` with the platform's `action_key` in `servers/microsoft-365.yaml`:
the platform proposes it, a person approves it, and only then does the call reach this server. The rules
below hold even so, because the server is the last door before Microsoft 365:

- **No mail is sent but by `send_draft` and `send_reply`.** `create_draft` and `draft_reply` write a draft
  and never send; `send_draft` sends a draft only as a whole, by its id, and its result names the subject
  and the recipients that left.
- **A reply goes to the sender of the message it answers, and nobody else** (`draft_reply`, `send_reply`):
  the address given is that message's `from`, or nothing is written (`refused`), so that what the person
  who approved was shown is where it leaves. A `replyTo` that differs from the sender is refused too. No
  reply-all, no copy, no attachment added, the person's own mailbox only.
- **Nobody sends as someone else without an explicit delegation.** A call that names another person's
  mailbox (`mailbox`) to send from, or to write the calendar of (an invitation is a mail), is refused
  with `delegation_required` before any request that could send, unless the connector's `delegations`
  names this person for that mailbox. Graph's own rights (Exchange full access, send as) still apply on
  top: the delegation is an extra, explicit gate, not a replacement. A draft whose sender is not the
  mailbox it is sent from is refused the same way.
- **Every write carries an idempotency key** (`action_key`, filled by the platform, stable for one
  action): a replay never doubles the effect. A draft carries the key as a named extended property, found
  again (in the drafts, then the sent items) before anything is created or sent; an event carries it as
  Graph's `transactionId`; a file saved to a site is recognised by its path and size. The server stores
  nothing itself.
- Bodies are plain text; a draft has no attachment; a file saved is at most `MAX_FILE_BYTES`.
- **A Teams message goes to one colleague, from the person, in their one-to-one chat** (stage 5,
  `send_chat_message`): never to a group, a channel or a meeting chat, never with a mention nor an
  attachment, never to someone outside the person's own tenant (`refused`, nothing sent). Graph keeps no
  idempotency key on a chat message: a replay is recognised by the same text from the person in that chat
  within `CHAT_REPLAY_WINDOW`, and sends nothing.

Every result carries `source` and `as_of`. Subjects, names and file names come from third parties: they are
data, and a file name is sanitised before it becomes a path.
"""

from __future__ import annotations

import base64
import binascii
import html
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel

from .errors import Failure, invalid
from .graph import Graph
from .tools import SOURCE, address_of, graph_moment, iso, parse_moment, visible_text

#: Graph's named extended property that carries the idempotency key on a message: a fixed namespace GUID of
#: this plugin, the name, the value. Found again with `$filter=singleValueExtendedProperties/any(...)`.
KEY_PROPERTY = "String {7c9a1e52-3b44-4d6b-9a0e-5f1d2c8b6a31} Name tranibor_action_key"
#: The same on a draft about to be sent: the key of the send, which survives into the sent items, so that a
#: replayed send finds what it already sent (the draft itself is gone once sent).
SEND_KEY_PROPERTY = "String {7c9a1e52-3b44-4d6b-9a0e-5f1d2c8b6a31} Name tranibor_send_key"
#: The same on a reply draft once its text is written: `createReply` makes the draft without it, so a replay
#: tells a reply still to be written from one that is complete.
REPLY_PROPERTY = "String {7c9a1e52-3b44-4d6b-9a0e-5f1d2c8b6a31} Name tranibor_reply_written"
MAX_RECIPIENTS = 20
MAX_SUBJECT = 255
MAX_BODY = 100_000
MAX_ATTENDEES = 20
MAX_EVENT = timedelta(days=7)
#: Graph's simple upload takes up to 250 MB; the server stays far below it, in memory, for a mail attachment.
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FOLDER_DEPTH = 8
#: A Teams message's text: plain, newlines kept, at most this many characters.
MAX_CHAT_TEXT = 4000
#: How far back a replay of a Teams message is looked for (the same text from the person in the same chat).
CHAT_REPLAY_WINDOW = timedelta(hours=12)
CHAT_PAGE = 50
GRAPH_USERS = "https://graph.microsoft.com/v1.0/users"

_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_OPAQUE = re.compile(r"^[A-Za-z0-9_=+.-]{1,512}$")
#: A Teams chat id as Graph writes it, e.g. `19:…@unq.gbl.spaces` or `19:…@thread.v2`.
_OPAQUE_CHAT = re.compile(r"^[A-Za-z0-9_:@.=+-]{1,512}$")
_SITE = re.compile(r"^[A-Za-z0-9.-]{1,253},[0-9a-fA-F-]{36},[0-9a-fA-F-]{36}$")
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SEGMENT = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f~#%&{}]{1,100}$")


class Draft(BaseModel):
    source: str = SOURCE
    as_of: str
    draft_id: str
    #: Whose mailbox it sits in: `me` (the person's own) or the address of the shared or delegated one.
    mailbox: str
    subject: str | None
    to: list[str]
    cc: list[str]
    #: False when this key had already made this draft: nothing was created again.
    created: bool
    #: True when this key's message has already left (sent): `draft_id` then names the sent message.
    already_sent: bool
    idempotency_key: str


class Sent(BaseModel):
    source: str = SOURCE
    as_of: str
    sent: bool
    #: True when this key had already sent it: nothing was sent again.
    already_sent: bool
    mailbox: str
    subject: str | None
    to: list[str]
    cc: list[str]
    idempotency_key: str


class EventWritten(BaseModel):
    source: str = SOURCE
    as_of: str
    event_id: str
    #: Whose calendar: `me` or the address of the delegated one.
    mailbox: str
    subject: str | None
    start: str | None
    end: str | None
    attendees: list[str]
    #: Graph mails the invitation or the update to the attendees, from the calendar's owner.
    invitations_sent_by_graph: bool
    idempotency_key: str


class FileSaved(BaseModel):
    source: str = SOURCE
    as_of: str
    saved: bool
    #: True when the file was already there with the same size: nothing was written again.
    already_saved: bool
    site_id: str
    path: str
    item_id: str | None
    web_url: str | None
    size: int
    idempotency_key: str


class ChatMessageSent(BaseModel):
    source: str = SOURCE
    as_of: str
    #: The one-to-one chat of the person and `to` (Graph returns the existing one when there is one).
    chat_id: str
    message_id: str
    #: The colleague it went to, as asked.
    to: str
    #: When Teams recorded the message.
    sent_at: str | None
    #: True when this message had already been sent (a replay): nothing was sent again.
    already_sent: bool
    idempotency_key: str


def key_of(value: str) -> str:
    if not isinstance(value, str) or not _KEY.match(value):
        raise invalid("`action_key` is 8 to 128 characters of letters, digits and `._:-` (the platform fills it)")
    return value


def opaque(value: str, name: str) -> str:
    if not isinstance(value, str) or not _OPAQUE.match(value):
        raise invalid(f"`{name}` is an id as Graph returned it")
    return value


def _recipients(values: list[str] | None, name: str, *, required: bool = False) -> list[str]:
    values = values or []
    if required and not values:
        raise invalid(f"`{name}` needs at least one address")
    if len(values) > MAX_RECIPIENTS:
        raise invalid(f"`{name}` has at most {MAX_RECIPIENTS} addresses")
    seen: list[str] = []
    for value in values:
        address = address_of(value, name)
        if address not in seen:
            seen.append(address)
    return seen


def _text(value: str, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid(f"`{name}` is a non-empty text")
    if len(value) > limit:
        raise invalid(f"`{name}` is at most {limit} characters")
    return value


def _mail_addresses(items: Any) -> list[str]:
    found: list[str] = []
    for item in items if isinstance(items, list) else []:
        email = item.get("emailAddress") if isinstance(item, dict) else None
        address = email.get("address") if isinstance(email, dict) else None
        if isinstance(address, str) and address:
            found.append(address.lower())
    return found


def _quote(segment: str) -> str:
    return quote(segment, safe="@")


def safe_name(value: str) -> str:
    """A file name from a third party, as a SharePoint-safe single segment."""
    name = _BAD_NAME.sub("_", value).strip().strip(".")
    name = re.sub(r"\s+", " ", name)[:120].strip()
    if not name or name.startswith("~"):
        raise invalid("the file name is empty once made safe: give `file_name`")
    return name


def safe_folder(value: str) -> list[str]:
    parts = [p for p in value.strip().strip("/").split("/") if p]
    if len(parts) > MAX_FOLDER_DEPTH:
        raise invalid(f"`folder_path` is at most {MAX_FOLDER_DEPTH} levels deep")
    for part in parts:
        if part in (".", "..") or not _SEGMENT.match(part) or part.endswith("."):
            raise invalid("`folder_path` is folder names separated by `/`, without `..`, `\\` nor reserved characters")
    return parts


def chat_html(text: str) -> str:
    """Plain text as the minimal HTML Teams shows as written: escaped, each line break a `<br>`."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "<br>".join(html.escape(line, quote=False) for line in lines)


def reply_body(text: str, quoted: Any) -> dict[str, str]:
    """The person's plain text above what `createReply` quoted of the original: escaped into its HTML when the
    quote is HTML, plain otherwise."""
    content = quoted.get("content") if isinstance(quoted, dict) else None
    if not isinstance(content, str) or not content.strip():
        return {"contentType": "text", "content": text}
    if str(quoted.get("contentType", "")).lower() != "html":
        return {"contentType": "text", "content": f"{text}\n\n{content}"}
    opening = re.search(r"<body\b[^>]*>", content, re.IGNORECASE)
    at = opening.end() if opening else 0
    return {"contentType": "html", "content": f"{content[:at]}<div>{chat_html(text)}</div><br>{content[at:]}"}


def _only(address: str) -> dict[str, Any]:
    """The recipients of a reply: `address` alone, the copies emptied."""
    return {"toRecipients": [{"emailAddress": {"address": address}}], "ccRecipients": [], "bccRecipients": []}


def _bound(user: str) -> dict[str, Any]:
    """A member of a one-to-one chat, bound by directory id or user principal name (an OData key: `'` doubled)."""
    key = user.replace("'", "''")
    return {
        "@odata.type": "#microsoft.graph.aadUserConversationMember",
        "roles": ["owner"],
        "user@odata.bind": f"{GRAPH_USERS}('{key}')",
    }


class Writes:
    def __init__(
        self,
        graph: Graph,
        delegations: Mapping[str, frozenset[str]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.graph = graph
        self.delegations = dict(delegations or {})
        self.clock = clock or (lambda: datetime.now(UTC))

    # ─────────────────────────── whose mailbox ───────────────────────────

    async def _own_addresses(self, token: str) -> set[str]:
        me = await self.graph.get(token, "/me", {"$select": "userPrincipalName,mail"})
        found = {v.lower() for k in ("userPrincipalName", "mail") if isinstance(v := me.get(k), str) and v}
        if not found:
            raise Failure("identity_unavailable", "Microsoft Graph did not say who the person is")
        return found

    async def _mailbox(self, token: str, mailbox: str | None) -> tuple[str, str, set[str] | None]:
        """`(path prefix, label, the person's own addresses when another mailbox is named)`."""
        if mailbox is None:
            return "/me", "me", None
        address = address_of(mailbox, "mailbox")
        own = await self._own_addresses(token)
        if address in own:
            return "/me", "me", None
        return f"/users/{_quote(address)}", address, own

    def _require_delegation(self, own: set[str] | None, label: str, what: str) -> None:
        """Refuse before anything is sent from, or written in, a mailbox the connector does not delegate."""
        if own is None:
            return
        if not any(label in self.delegations.get(person, frozenset()) for person in own):
            raise Failure(
                "delegation_required",
                f"{what} as {label} needs an explicit delegation: the connector's `delegations` does not name this "
                "person for that mailbox, so nothing was sent nor written",
            )

    # ─────────────────────────── mail ───────────────────────────

    @staticmethod
    def _key_filter(key: str, prop: str) -> dict[str, str]:
        return {
            "$filter": f"singleValueExtendedProperties/any(ep: ep/id eq '{prop}' and ep/value eq '{key}')",
            "$select": "id,subject,toRecipients,ccRecipients,isDraft",
            "$top": "5",
        }

    async def _with_key(
        self, token: str, prefix: str, key: str, prop: str = KEY_PROPERTY, folder: str | None = None
    ) -> dict[str, Any] | None:
        path = f"{prefix}/mailFolders/{folder}/messages" if folder else f"{prefix}/messages"
        found = await self.graph.get(token, path, self._key_filter(key, prop))
        items = found.get("value")
        first = items[0] if isinstance(items, list) and items else None
        return first if isinstance(first, dict) else None

    async def create_draft(
        self,
        token: str,
        action_key: str,
        subject: str,
        body: str,
        to: list[str],
        cc: list[str] | None = None,
        mailbox: str | None = None,
    ) -> Draft:
        key = key_of(action_key)
        subject, body = _text(subject, "subject", MAX_SUBJECT), _text(body, "body", MAX_BODY)
        recipients, copies = _recipients(to, "to", required=True), _recipients(cc, "cc")
        prefix, label, _ = await self._mailbox(token, mailbox)  # a draft is not a send: Graph's rights decide
        now = iso(self.clock())

        known = await self._with_key(token, prefix, key)
        if known is not None:
            return Draft(
                as_of=now,
                draft_id=str(known.get("id")),
                mailbox=label,
                subject=known.get("subject"),
                to=_mail_addresses(known.get("toRecipients")),
                cc=_mail_addresses(known.get("ccRecipients")),
                created=False,
                already_sent=known.get("isDraft") is False,
                idempotency_key=key,
            )
        made = await self.graph.write(
            "POST",
            token,
            f"{prefix}/messages",
            json={
                "subject": subject,
                "body": {"contentType": "text", "content": body},
                "toRecipients": [{"emailAddress": {"address": a}} for a in recipients],
                "ccRecipients": [{"emailAddress": {"address": a}} for a in copies],
                "singleValueExtendedProperties": [{"id": KEY_PROPERTY, "value": key}],
            },
        )
        draft_id = made.get("id")
        if not isinstance(draft_id, str) or not draft_id:
            raise Failure("upstream_error", "Microsoft Graph made a draft without an id")
        return Draft(
            as_of=now,
            draft_id=draft_id,
            mailbox=label,
            subject=subject,
            to=recipients,
            cc=copies,
            created=True,
            already_sent=False,
            idempotency_key=key,
        )

    async def send_draft(self, token: str, action_key: str, draft_id: str, mailbox: str | None = None) -> Sent:
        key = key_of(action_key)
        draft_id = opaque(draft_id, "draft_id")
        prefix, label, own = await self._mailbox(token, mailbox)
        self._require_delegation(own, label, "sending")  # before any request that could send
        now = iso(self.clock())

        def sent(message: dict[str, Any], *, already: bool) -> Sent:
            return Sent(
                as_of=now,
                sent=True,
                already_sent=already,
                mailbox=label,
                subject=message.get("subject"),
                to=_mail_addresses(message.get("toRecipients")),
                cc=_mail_addresses(message.get("ccRecipients")),
                idempotency_key=key,
            )

        try:
            draft = await self.graph.get(
                token,
                f"{prefix}/messages/{_quote(draft_id)}",
                {"$select": "id,subject,toRecipients,ccRecipients,isDraft,from"},
            )
        except Failure as failure:
            if failure.code != "not_found":
                raise
            gone = await self._with_key(token, prefix, key, SEND_KEY_PROPERTY, "sentitems")
            if gone is None:
                raise Failure(
                    "not_found", "there is no such draft in that mailbox, and none was sent with this key"
                ) from None
            return sent(gone, already=True)
        if draft.get("isDraft") is not True:
            if await self._with_key(token, prefix, key, SEND_KEY_PROPERTY, "sentitems") is not None:
                return sent(draft, already=True)
            raise invalid("`draft_id` is a message that is not a draft: only a draft is sent")
        origin = draft.get("from")
        email = origin.get("emailAddress") if isinstance(origin, dict) else None
        sender = email.get("address") if isinstance(email, dict) else None
        if isinstance(sender, str) and sender:
            allowed = {label} if own is not None else await self._own_addresses(token)
            if sender.lower() not in allowed:
                raise Failure(
                    "delegation_required",
                    f"the draft is written as {sender.lower()}, not as the mailbox it is sent from: nothing was sent",
                )
        # Stamp the send's own key first: if the call dies after the send, its replay finds the sent message.
        await self.graph.write(
            "PATCH",
            token,
            f"{prefix}/messages/{_quote(draft_id)}",
            json={"singleValueExtendedProperties": [{"id": SEND_KEY_PROPERTY, "value": key}]},
        )
        await self.graph.write("POST", token, f"{prefix}/messages/{_quote(draft_id)}/send")
        return sent(draft, already=False)

    # ─────────────────────────── replies ───────────────────────────

    @staticmethod
    def _require_sender(original: dict[str, Any], to: str) -> None:
        """`to` is the sender of the message and nothing redirects the answer, else nothing is written."""
        sender = _mail_addresses([original.get("from")])
        if sender != [to]:
            raise Failure("refused", f"{to} is not the address the message comes from: nothing was written")
        reply_to = original.get("replyTo") or []
        if _mail_addresses(reply_to) != sender * len(reply_to):
            raise Failure(
                "refused",
                "the message asks for replies at another address than its sender's (`replyTo`), a classic "
                "sign of fraud: nothing was written. Check with the sender by another way.",
            )

    async def _original(self, token: str, message_id: str, to: str) -> None:
        original = await self.graph.get(
            token, f"/me/messages/{_quote(message_id)}", {"$select": "id,from,replyTo,isDraft"}
        )
        if original.get("isDraft") is True:
            raise invalid("`message_id` is a draft: only a message that was sent or received is replied to")
        self._require_sender(original, to)

    async def _write_reply(
        self, token: str, key: str, message_id: str, to: str, text: str
    ) -> tuple[dict[str, Any], bool]:
        """`(the reply draft of this key, whether this call wrote it)`, written once."""
        written = await self._with_key(token, "/me", key, REPLY_PROPERTY)
        if written is not None:
            return written, False
        stamp = [{"id": KEY_PROPERTY, "value": key}]
        made = await self._with_key(token, "/me", key)  # made by an earlier call that died before writing it
        if made is None:
            made = await self.graph.write(
                "POST",
                token,
                f"/me/messages/{_quote(message_id)}/createReply",
                json={"message": {**_only(to), "singleValueExtendedProperties": stamp}},
            )
        else:
            made = await self.graph.get(
                token, f"/me/messages/{_quote(str(made.get('id')))}", {"$select": "id,subject,body,isDraft"}
            )
        draft_id = made.get("id")
        if not isinstance(draft_id, str) or not draft_id:
            raise Failure("upstream_error", "Microsoft Graph made a draft without an id")
        # One PATCH: the text, the one recipient and the keys, so a draft marked written is complete.
        await self.graph.write(
            "PATCH",
            token,
            f"/me/messages/{_quote(draft_id)}",
            json={
                **_only(to),
                "body": reply_body(text, made.get("body")),
                "singleValueExtendedProperties": [*stamp, {"id": REPLY_PROPERTY, "value": key}],
            },
        )
        return {"id": draft_id, "subject": made.get("subject"), **_only(to), "isDraft": True}, True

    async def draft_reply(self, token: str, action_key: str, message_id: str, to: str, text: str) -> Draft:
        key = key_of(action_key)
        message_id = opaque(message_id, "message_id")
        recipient = address_of(to, "to")
        text = _text(text, "text", MAX_BODY)
        now = iso(self.clock())

        known = await self._with_key(token, "/me", key, REPLY_PROPERTY)
        if known is None:
            await self._original(token, message_id, recipient)  # before anything is written
            known, created = await self._write_reply(token, key, message_id, recipient, text)
        else:
            created = False
        return Draft(
            as_of=now,
            draft_id=str(known.get("id")),
            mailbox="me",
            subject=known.get("subject"),
            to=_mail_addresses(known.get("toRecipients")),
            cc=_mail_addresses(known.get("ccRecipients")),
            created=created,
            already_sent=known.get("isDraft") is False,
            idempotency_key=key,
        )

    async def send_reply(self, token: str, action_key: str, message_id: str, to: str, text: str) -> Sent:
        key = key_of(action_key)
        message_id = opaque(message_id, "message_id")
        recipient = address_of(to, "to")
        text = _text(text, "text", MAX_BODY)
        now = iso(self.clock())

        def sent(message: dict[str, Any], *, already: bool) -> Sent:
            return Sent(
                as_of=now,
                sent=True,
                already_sent=already,
                mailbox="me",
                subject=message.get("subject"),
                to=_mail_addresses(message.get("toRecipients")),
                cc=_mail_addresses(message.get("ccRecipients")),
                idempotency_key=key,
            )

        gone = await self._with_key(token, "/me", key, SEND_KEY_PROPERTY, "sentitems")
        if gone is not None:
            return sent(gone, already=True)
        await self._original(token, message_id, recipient)  # before anything is written
        reply, _ = await self._write_reply(token, key, message_id, recipient, text)
        if reply.get("isDraft") is False:
            return sent(reply, already=True)
        path = f"/me/messages/{_quote(str(reply.get('id')))}"
        # The recipients again, whatever happened to the draft since, and the send's key before the send.
        await self.graph.write(
            "PATCH",
            token,
            path,
            json={**_only(recipient), "singleValueExtendedProperties": [{"id": SEND_KEY_PROPERTY, "value": key}]},
        )
        await self.graph.write("POST", token, f"{path}/send")
        return sent({**reply, **_only(recipient)}, already=False)

    # ─────────────────────────── calendar ───────────────────────────

    @staticmethod
    def _slot(moment: datetime) -> dict[str, str]:
        return {"dateTime": moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}

    @staticmethod
    def _attendees(values: list[str]) -> list[dict[str, Any]]:
        return [{"emailAddress": {"address": a}, "type": "required"} for a in values]

    def _event_result(self, event: dict[str, Any], label: str, key: str, asked: list[str]) -> EventWritten:
        start, end = graph_moment(event.get("start")), graph_moment(event.get("end"))
        found = _mail_addresses(event.get("attendees")) or asked
        event_id = event.get("id")
        if not isinstance(event_id, str) or not event_id:
            raise Failure("upstream_error", "Microsoft Graph answered an event without an id")
        return EventWritten(
            as_of=iso(self.clock()),
            event_id=event_id,
            mailbox=label,
            subject=event.get("subject"),
            start=iso(start) if start else None,
            end=iso(end) if end else None,
            attendees=found,
            invitations_sent_by_graph=bool(found),
            idempotency_key=key,
        )

    async def create_event(
        self,
        token: str,
        action_key: str,
        subject: str,
        start: str,
        end: str,
        attendees: list[str] | None = None,
        location: str | None = None,
        body: str | None = None,
        mailbox: str | None = None,
    ) -> EventWritten:
        key = key_of(action_key)
        subject = _text(subject, "subject", MAX_SUBJECT)
        low, high = parse_moment(start, "start"), parse_moment(end, "end")
        if high <= low:
            raise invalid("`end` is after `start`")
        if high - low > MAX_EVENT:
            raise invalid(f"an event lasts at most {MAX_EVENT.days} days")
        people = _recipients(attendees, "attendees")
        if len(people) > MAX_ATTENDEES:
            raise invalid(f"`attendees` has at most {MAX_ATTENDEES} addresses")
        prefix, label, own = await self._mailbox(token, mailbox)
        self._require_delegation(own, label, "writing the calendar")  # Graph mails the invitations
        payload: dict[str, Any] = {
            "subject": subject,
            "start": self._slot(low),
            "end": self._slot(high),
            "attendees": self._attendees(people),
            "transactionId": key,
        }
        if location:
            payload["location"] = {"displayName": _text(location, "location", MAX_SUBJECT)}
        if body:
            payload["body"] = {"contentType": "text", "content": _text(body, "body", MAX_BODY)}
        made = await self.graph.write(
            "POST", token, f"{prefix}/events", json=payload, headers={"Prefer": 'outlook.timezone="UTC"'}
        )
        return self._event_result(made, label, key, people)

    async def update_event(
        self,
        token: str,
        action_key: str,
        event_id: str,
        subject: str | None = None,
        start: str | None = None,
        end: str | None = None,
        attendees: list[str] | None = None,
        location: str | None = None,
        body: str | None = None,
        mailbox: str | None = None,
    ) -> EventWritten:
        """Changes only what is given; the same call twice leaves the same event (a PATCH of the same values)."""
        key = key_of(action_key)
        event_id = opaque(event_id, "event_id")
        patch: dict[str, Any] = {}
        if subject is not None:
            patch["subject"] = _text(subject, "subject", MAX_SUBJECT)
        if (start is None) != (end is None):
            raise invalid("give `start` and `end` together")
        if start is not None and end is not None:
            low, high = parse_moment(start, "start"), parse_moment(end, "end")
            if high <= low or high - low > MAX_EVENT:
                raise invalid(f"`end` is after `start`, at most {MAX_EVENT.days} days")
            patch["start"], patch["end"] = self._slot(low), self._slot(high)
        people: list[str] = []
        if attendees is not None:
            people = _recipients(attendees, "attendees")
            patch["attendees"] = self._attendees(people)
        if location is not None:
            patch["location"] = {"displayName": _text(location, "location", MAX_SUBJECT)}
        if body is not None:
            patch["body"] = {"contentType": "text", "content": _text(body, "body", MAX_BODY)}
        if not patch:
            raise invalid("give at least one of `subject`, `start` and `end`, `attendees`, `location`, `body`")
        prefix, label, own = await self._mailbox(token, mailbox)
        self._require_delegation(own, label, "writing the calendar")
        done = await self.graph.write(
            "PATCH",
            token,
            f"{prefix}/events/{_quote(event_id)}",
            json=patch,
            headers={"Prefer": 'outlook.timezone="UTC"'},
        )
        return self._event_result(done, label, key, people)

    # ─────────────────────────── Teams ───────────────────────────

    async def _me(self, token: str) -> tuple[str, set[str]]:
        """The person's directory id and own addresses."""
        me = await self.graph.get(token, "/me", {"$select": "id,userPrincipalName,mail"})
        user_id = me.get("id")
        found = {v.lower() for k in ("userPrincipalName", "mail") if isinstance(v := me.get(k), str) and v}
        if not isinstance(user_id, str) or not _OPAQUE.match(user_id) or not found:
            raise Failure("identity_unavailable", "Microsoft Graph did not say who the person is")
        return user_id, found

    @staticmethod
    def _require_colleague(members: list[dict[str, Any]], me: str, to: str) -> None:
        """The chat is the person and one other member of the person's own tenant, else nothing is sent."""
        mine = next((m for m in members if m.get("userId") == me), None)
        others = [m for m in members if m.get("userId") != me]
        tenant = mine.get("tenantId") if mine else None
        if mine is None or len(others) != 1 or not isinstance(tenant, str) or not tenant:
            raise Failure("refused", f"the chat with {to} is not a one-to-one chat of the person: nothing was sent")
        other = others[0]
        if other.get("@odata.type") not in (None, "#microsoft.graph.aadUserConversationMember"):
            raise Failure("refused", f"{to} is not a person of the organisation's directory: nothing was sent")
        if other.get("tenantId") != tenant:
            raise Failure(
                "refused", f"{to} belongs to another organisation than the person's: nothing was sent to them"
            )

    async def send_chat_message(self, token: str, action_key: str, to: str, text: str) -> ChatMessageSent:
        key = key_of(action_key)
        recipient = address_of(to, "to")
        text = _text(text, "text", MAX_CHAT_TEXT)
        content = chat_html(text)
        me, own = await self._me(token)
        if recipient in own:
            raise invalid("`to` is the person themself: a Teams message goes to a colleague")
        now = self.clock()

        # Graph's one-to-one chat of the two: the existing one when there is one, never a group. The person is
        # bound by their own id, so the chat is theirs and the message is sent as them, never as someone else.
        try:
            chat = await self.graph.write(
                "POST",
                token,
                "/chats",
                json={"chatType": "oneOnOne", "members": [_bound(me), _bound(recipient)]},
            )
        except Failure as failure:
            if failure.code not in ("not_found", "invalid_arguments"):
                raise
            raise Failure(
                "refused",
                f"{recipient} is not a colleague Microsoft 365 knows in the person's organisation: nothing was sent",
            ) from None
        chat_id = chat.get("id")
        if not isinstance(chat_id, str) or not _OPAQUE_CHAT.match(chat_id):
            raise Failure("upstream_error", "Microsoft Graph answered a chat without a usable id")
        if chat.get("chatType") != "oneOnOne":
            raise Failure("refused", f"Microsoft Graph answered a {chat.get('chatType')} chat: nothing was sent")
        path = f"/chats/{quote(chat_id, safe='')}"
        members = await self.graph.get(token, f"{path}/members")
        value = members.get("value")
        listed = [m for m in value if isinstance(m, dict)] if isinstance(value, list) else []
        self._require_colleague(listed, me, recipient)

        def done(message: dict[str, Any], *, already: bool) -> ChatMessageSent:
            message_id = message.get("id")
            if not isinstance(message_id, str) or not message_id:
                raise Failure("upstream_error", "Microsoft Graph answered a message without an id")
            created = graph_moment(message.get("createdDateTime"))
            return ChatMessageSent(
                as_of=iso(now),
                chat_id=chat_id,
                message_id=message_id,
                to=recipient,
                sent_at=iso(created) if created else None,
                already_sent=already,
                idempotency_key=key,
            )

        # A replay: the same text from the person in this chat, lately. Graph keeps no key on a chat message.
        recent = await self.graph.get(
            token, f"{path}/messages", {"$top": str(CHAT_PAGE), "$orderby": "createdDateTime desc"}
        )
        wanted = visible_text(content)
        for message in recent.get("value") or []:
            if not isinstance(message, dict) or message.get("messageType") != "message":
                continue
            if message.get("deletedDateTime"):
                continue
            sender = message.get("from")
            user = sender.get("user") if isinstance(sender, dict) else None
            created = graph_moment(message.get("createdDateTime"))
            body = message.get("body")
            if (
                isinstance(user, dict)
                and user.get("id") == me
                and created is not None
                and created >= now - CHAT_REPLAY_WINDOW
                and isinstance(body, dict)
                and visible_text(body.get("content")) == wanted
            ):
                return done(message, already=True)

        sent = await self.graph.write(
            "POST", token, f"{path}/messages", json={"body": {"contentType": "html", "content": content}}
        )
        return done(sent, already=False)

    # ─────────────────────────── SharePoint ───────────────────────────

    async def save_attachment_to_site(
        self,
        token: str,
        action_key: str,
        message_id: str,
        attachment_id: str,
        site_id: str,
        folder_path: str,
        file_name: str | None = None,
        mailbox: str | None = None,
    ) -> FileSaved:
        key = key_of(action_key)
        message_id, attachment_id = opaque(message_id, "message_id"), opaque(attachment_id, "attachment_id")
        if not _SITE.match(site_id or ""):
            raise invalid("`site_id` is a site id as Graph writes it: `hostname,site collection id,site id`")
        folder = safe_folder(folder_path)
        chosen = safe_name(file_name) if file_name else None  # refused before Graph is asked anything
        prefix, _, _ = await self._mailbox(token, mailbox)  # reading a shared mailbox: Graph's rights decide
        attachment = await self.graph.get(
            token,
            f"{prefix}/messages/{_quote(message_id)}/attachments/{_quote(attachment_id)}",
            {"$select": "id,name,size,contentType,isInline,contentBytes"},
        )
        if attachment.get("@odata.type") != "#microsoft.graph.fileAttachment":
            raise invalid("the attachment is not a file (an item or a reference): only a file is saved")
        encoded = attachment.get("contentBytes")
        try:
            data = base64.b64decode(encoded if isinstance(encoded, str) else "", validate=True)
        except (binascii.Error, ValueError):
            raise Failure("upstream_error", "Microsoft Graph answered an attachment without readable content") from None
        if len(data) > MAX_FILE_BYTES:
            raise invalid(f"the attachment is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        name = chosen or safe_name(str(attachment.get("name") or ""))
        path = "/".join([*folder, name])
        drive = f"/sites/{_quote(site_id)}/drive/root:/{'/'.join(quote(p, safe='') for p in (*folder, name))}"
        now = iso(self.clock())

        try:
            there = await self.graph.get(token, drive, {"$select": "id,name,size,webUrl"})
        except Failure as failure:
            if failure.code != "not_found":
                raise
        else:
            if there.get("size") == len(data):
                return FileSaved(
                    as_of=now,
                    saved=True,
                    already_saved=True,
                    site_id=site_id,
                    path=path,
                    item_id=there.get("id"),
                    web_url=there.get("webUrl"),
                    size=len(data),
                    idempotency_key=key,
                )
            raise Failure("conflict", f"a different file is already at {path}: nothing was written", 409)
        put = await self.graph.write(
            "PUT",
            token,
            f"{drive}:/content",
            content=data,
            params={"@microsoft.graph.conflictBehavior": "fail"},
            headers={"Content-Type": "application/octet-stream"},
        )
        return FileSaved(
            as_of=now,
            saved=True,
            already_saved=False,
            site_id=site_id,
            path=path,
            item_id=put.get("id"),
            web_url=put.get("webUrl"),
            size=len(data),
            idempotency_key=key,
        )
