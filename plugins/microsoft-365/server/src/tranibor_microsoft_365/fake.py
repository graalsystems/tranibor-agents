# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Microsoft Graph, served as an `httpx` transport (`M365_FAKE=1`).

It answers the reads the server makes (`/me/calendarView`, `/me/messages`, `/me/chats`,
`/me/chats/{id}/messages`) for a small tenant, `example.test`, seeded relative to the hour it starts:

- `camille.martin@example.test`, whose data it serves for any token;
- `alex.durand@example.test`, with whom Camille has two one-to-one meetings, a meeting of three, a mail
  thread, a one-to-one chat and a group chat;
- `sam.petit@example.test`, a third person: a one-to-one meeting with Camille, a mail about Alex that
  Alex never received, and a group chat without Alex.

Stage 4 adds the writes (drafts, sending, events, a file saved to a site) on the same tenant, in memory:

- Camille may reach her own mailbox, the shared mailbox `desk@example.test` and the delegated one of
  `jordan.leroy@example.test` (Exchange's rights, which the server's own `delegations` gate comes on top
  of); `alex.durand@example.test`'s mailbox is refused to her (403), whatever the server says.
- A draft is an unsent message of the mailbox, `from` its owner; `/send` moves it to the sent items under
  a new id, keeping its idempotency key. An event created twice with one `transactionId` is one event.
- `createReply` makes a reply draft in the thread, addressed to the message's `replyTo` else its sender,
  quoting it in HTML, and takes the writable properties given in `message`, as Graph documents.
- One site, `SITE`, is granted to the application (`Sites.Selected`); `OTHER_SITE` is not (403). A file is
  written with `conflictBehavior=fail`: a name already there is a 409.
- The seeded mail `m-invoice` of Camille carries one file attachment, `att-invoice`.

Stage 5 adds the Teams message (`POST /chats`, `GET /chats/{id}/members`, `GET` and `POST
/chats/{id}/messages`): Camille's one-to-one chat with Alex exists already (Graph returns it), one with Sam is
created on the first message; `PARTNER` is a person of another tenant that the directory still resolves (a
federated user), whom the server must refuse; any other address is unknown to the directory (404).

Tokens it treats specially: `fake-expired` is refused (401), `fake-calendar-only` reads the calendar
but is refused mail and chats (403, a tenant that consented to `Calendars.Read` only), `fake-stage-3` reads
all three but is refused every write (403, a tenant that consented to stage 3 only), `fake-stage-4` makes
the stage 4 writes but is refused a Teams chat or message (403); `fake:<address>`
reads the mailbox of `<address>`, empty for anyone but Camille. Like Graph, its `$search` is fuzzy: it
also matches an address written in a message's text, which the server must not return.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

import httpx

from .config import GRAPH_URL

DOMAIN = "example.test"
CAMILLE = f"camille.martin@{DOMAIN}"
ALEX = f"alex.durand@{DOMAIN}"
SAM = f"sam.petit@{DOMAIN}"
ROOM = f"room-river@{DOMAIN}"
EXPIRED = "fake-expired"
CALENDAR_ONLY = "fake-calendar-only"
STAGE_3 = "fake-stage-3"
STAGE_4 = "fake-stage-4"
DESK = f"desk@{DOMAIN}"
EXECUTIVE = f"jordan.leroy@{DOMAIN}"
VENDOR = "accounts@boreal-conseil.example"
SITE = f"{DOMAIN},0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0,1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
OTHER_SITE = f"{DOMAIN},9f8e7d6c-5b4a-4938-8271-605f4e3d2c1b,2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e"
INVOICE_BYTES = b"%PDF-1.4 fake invoice of Boreal Conseil"
NAMES = {
    CAMILLE: "Camille Martin",
    ALEX: "Alex Durand",
    SAM: "Sam Petit",
    ROOM: "Room River",
    DESK: "Desk",
    EXECUTIVE: "Jordan Leroy",
    VENDOR: "Boréal Conseil accounts",
}
#: The mailboxes each person may reach in Exchange (full access and send as); anyone else's is refused.
RIGHTS = {CAMILLE: {CAMILLE, DESK, EXECUTIVE}}
PARTNER = "lou.bernard@partner.example"
TENANT = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
OTHER_TENANT = "7e6d5c4b-3a29-4180-9f7e-6d5c4b3a2918"
NAMES[PARTNER] = "Lou Bernard"
IDS = {CAMILLE: "u-camille", ALEX: "u-alex", SAM: "u-sam", PARTNER: "u-lou"}
#: The tenant of each person the directory resolves; everyone but `PARTNER` is of Camille's.
TENANTS = {CAMILLE: TENANT, ALEX: TENANT, SAM: TENANT, PARTNER: OTHER_TENANT}
_BIND = re.compile(r"^https://graph\.microsoft\.com/v1\.0/users\('((?:[^']|'')+)'\)$")
_SEARCH = re.compile(r'^"participants:([^"]+)"$')


def _who(address: str) -> dict[str, Any]:
    return {"emailAddress": {"name": NAMES.get(address, address), "address": address}}


def _at(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slot(moment: datetime) -> dict[str, str]:
    return {"dateTime": moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.0000000"), "timeZone": "UTC"}


def _event(
    subject: str,
    start: datetime,
    minutes: int,
    organizer: str,
    attendees: list[str],
    *,
    owner: str = CAMILLE,
    resources: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "id": f"AAMk-{subject.lower().replace(' ', '-').replace('/', '')}-{int(start.timestamp())}",
        "subject": subject,
        "start": _slot(start),
        "end": _slot(start + timedelta(minutes=minutes)),
        "isAllDay": False,
        "organizer": _who(organizer),
        "attendees": [{**_who(a), "type": "required", "status": {"response": "accepted"}} for a in attendees]
        + [{**_who(r), "type": "resource", "status": {"response": "accepted"}} for r in resources],
        "isOrganizer": organizer == owner,
        "isOnlineMeeting": True,
        "isCancelled": False,
        "body": {"contentType": "html", "content": "<p>Never asked for: the body of an event.</p>"},
    }


def _message(
    conversation: str, received: datetime, sender: str, to: list[str], subject: str, preview: str, **extra: Any
) -> dict[str, Any]:
    return {
        "id": extra.pop("id", f"m-{conversation}-{int(received.timestamp())}"),
        "conversationId": conversation,
        "subject": subject,
        "receivedDateTime": _at(received),
        "from": _who(sender),
        "sender": _who(sender),
        "toRecipients": [_who(a) for a in to],
        "ccRecipients": [_who(a) for a in extra.pop("cc", [])],
        "bccRecipients": [],
        "replyTo": [_who(a) for a in extra.pop("reply_to", [])],
        "bodyPreview": preview,
        "isDraft": extra.pop("draft", False),
        "hasAttachments": True,
        "body": {"contentType": "html", "content": "<p>Never asked for: the full body.</p>"},
        **extra,
    }


def _chat_message(created: datetime, sender: str, html: str, kind: str = "message") -> dict[str, Any]:
    return {
        "id": f"cm-{int(created.timestamp())}",
        "messageType": kind,
        "createdDateTime": _at(created),
        "deletedDateTime": None,
        "from": {"user": {"id": IDS[sender], "displayName": NAMES[sender]}} if kind == "message" else None,
        "body": {"contentType": "html", "content": html},
        "attachments": [{"id": "a1", "name": "secret-plan.pdf"}],
    }


def _chat(chat_id: str, kind: str, members: list[str], updated: datetime, topic: str | None = None) -> dict[str, Any]:
    return {
        "id": chat_id,
        "chatType": kind,
        "topic": topic,
        "lastUpdatedDateTime": _at(updated),
        "members": [{"userId": IDS[a], "email": a, "displayName": NAMES[a]} for a in members],
    }


@dataclass
class Mailbox:
    events: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    chats: list[dict[str, Any]] = field(default_factory=list)
    chat_messages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    sent: list[dict[str, Any]] = field(default_factory=list)
    attachments: dict[str, dict[str, Any]] = field(default_factory=dict)


def seed(now: datetime) -> dict[str, Mailbox]:
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    camille = Mailbox(
        events=[
            _event("Alex / Camille", hour + timedelta(hours=2), 30, CAMILLE, [ALEX], resources=(ROOM,)),
            _event("Roadmap review", hour + timedelta(hours=26), 60, SAM, [CAMILLE, ALEX]),
            _event("Alex / Camille", hour - timedelta(days=7), 30, ALEX, [CAMILLE]),
            _event("Sam / Camille", hour + timedelta(hours=5), 30, CAMILLE, [SAM]),
            _event("Focus time", hour + timedelta(hours=3), 90, CAMILLE, []),
        ],
        messages=[
            _message(
                "conv-timeline",
                hour - timedelta(days=2),
                ALEX,
                [CAMILLE],
                "Project timeline",
                "Here is where the timeline stands. " + "The milestones move by a week. " * 12,
            ),
            _message(
                "conv-timeline",
                hour - timedelta(days=1),
                CAMILLE,
                [ALEX],
                "RE: Project timeline",
                "Thanks, let us talk about it on Thursday.",
                cc=[SAM],
            ),
            _message(
                "conv-budget",
                hour - timedelta(hours=20),
                SAM,
                [CAMILLE],
                "Budget",
                f"Between us: before we tell {ALEX}, the budget is cut.",
            ),
            _message(
                "conv-old",
                hour - timedelta(days=40),
                ALEX,
                [CAMILLE],
                "Old thread",
                "From a while ago.",
            ),
            _message("conv-draft", hour - timedelta(hours=3), CAMILLE, [ALEX], "Draft", "Not sent.", draft=True),
            _message(
                "conv-invoice",
                hour - timedelta(hours=6),
                VENDOR,
                [CAMILLE],
                "Boréal Conseil invoice 2026-11",
                "The invoice is attached.",
                id="m-invoice",
                body={
                    "contentType": "html",
                    "content": "<html><head><style>p {color: red}</style></head><body><p>Hello,</p>"
                    "<p>The invoice for November is attached &amp; due on the 30th.</p>"
                    "<script>track()</script></body></html>",
                },
            ),
        ],
        chats=[
            _chat("19:alex-camille@unq.gbl.spaces", "oneOnOne", [CAMILLE, ALEX], hour - timedelta(hours=1)),
            _chat("19:launch@thread.v2", "group", [CAMILLE, ALEX, SAM], hour - timedelta(hours=5), "Launch"),
            _chat("19:hiring@thread.v2", "group", [CAMILLE, SAM], hour - timedelta(hours=2), "Hiring"),
            _chat("19:meeting_roadmap@thread.v2", "meeting", [CAMILLE, ALEX, SAM], hour - timedelta(hours=4)),
        ],
        chat_messages={
            "19:alex-camille@unq.gbl.spaces": [
                _chat_message(hour - timedelta(hours=1), CAMILLE, "<p>See you <b>Thursday</b> &amp; thanks!</p>"),
                _chat_message(hour - timedelta(hours=3), ALEX, "<p>Can we move our meeting?</p>"),
                _chat_message(hour - timedelta(days=30), ALEX, "", kind="systemEventMessage"),
            ],
            "19:launch@thread.v2": [
                _chat_message(hour - timedelta(minutes=30), CAMILLE, "", kind="systemEventMessage"),
                _chat_message(hour - timedelta(hours=5), SAM, "<div>Launch moves to Monday.</div>"),
            ],
            "19:hiring@thread.v2": [_chat_message(hour - timedelta(hours=2), SAM, "<p>About Alex's role…</p>")],
            "19:meeting_roadmap@thread.v2": [_chat_message(hour - timedelta(hours=4), ALEX, "<p>Notes</p>")],
        },
    )
    camille.attachments["m-invoice"] = {
        "att-invoice": {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "id": "att-invoice",
            "name": "Invoice 2026-11.pdf",
            "contentType": "application/pdf",
            "isInline": False,
            "size": len(INVOICE_BYTES),
            "contentBytes": base64.b64encode(INVOICE_BYTES).decode(),
        },
        "att-item": {"@odata.type": "#microsoft.graph.itemAttachment", "id": "att-item", "name": "Forwarded mail"},
    }
    return {CAMILLE: camille, DESK: Mailbox(), EXECUTIVE: Mailbox()}


def _json(status: int, body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})


def _error(status: int, code: str) -> httpx.Response:
    return _json(status, {"error": {"code": code, "message": f"(fake) {code}"}})


class FakeGraph:
    """Callable as an `httpx.MockTransport` handler. `requests` keeps what was asked, for the tests."""

    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime.now(UTC)
        self.mailboxes = seed(self.now)
        self.requests: list[httpx.Request] = []
        #: The site files: site id -> path -> {id, size, webUrl, content}.
        self.sites: dict[str, dict[str, dict[str, Any]]] = {SITE: {}, OTHER_SITE: {}}
        self.counter = 0

    def next_id(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}-{self.counter}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not str(request.url).startswith(GRAPH_URL + "/"):
            return _error(400, "BadRequest")
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not token or token == EXPIRED:
            return _error(401, "InvalidAuthenticationToken")
        owner = token.removeprefix("fake:") if token.startswith("fake:") else CAMILLE
        mailbox = self.mailboxes.get(owner.lower(), Mailbox())
        path = unquote(request.url.path).removeprefix("/v1.0")
        query = dict(request.url.params)
        if path != "/me/calendarView" and token == CALENDAR_ONLY:
            return _error(403, "ErrorAccessDenied")
        if path == "/chats" or path.startswith("/chats/"):
            return self._teams(request, token, CAMILLE if token in (STAGE_3, STAGE_4) else owner.lower(), path)
        if request.method == "GET" and (own := self._own_mail(request, mailbox, path, query)) is not None:
            return own
        stage_4_read = "$filter" in query or path.startswith(("/me/messages/", "/me/mailFolders/", "/me/events/"))
        if request.method != "GET" or stage_4_read or path == "/me" or path.startswith(("/users/", "/sites/")):
            return self._stage_4(request, token, CAMILLE if token == STAGE_3 else owner.lower(), path, query)
        if path == "/me/calendarView":
            return self._page(request, query, self._calendar(mailbox, query))
        if path == "/me/messages":
            return self._page(request, query, self._search(mailbox, query.get("$search", "")))
        if path == "/me/chats":
            chats = sorted(mailbox.chats, key=lambda c: str(c["lastUpdatedDateTime"]), reverse=True)
            return self._page(request, query, chats)
        if path.startswith("/me/chats/") and path.endswith("/messages"):
            chat_id = path.removeprefix("/me/chats/").removesuffix("/messages")
            if chat_id not in mailbox.chat_messages:
                return _error(404, "NotFound")
            messages = sorted(mailbox.chat_messages[chat_id], key=lambda m: str(m["createdDateTime"]), reverse=True)
            return self._page(request, query, messages)
        return _error(404, "UnknownPath")

    # ─────────────────────────── the person's mailbox ───────────────────────────

    def _own_mail(
        self, request: httpx.Request, box: Mailbox, path: str, query: dict[str, str]
    ) -> httpx.Response | None:
        """`list_messages` and `read_message`: a folder's messages, one message, its attachments' names."""
        segments = path.removeprefix("/me/").split("/")
        if len(segments) == 3 and segments[0] == "mailFolders" and segments[2] == "messages":
            if "ep/id" in query.get("$filter", ""):
                return None  # stage 4's search of an idempotency key
            held = {"inbox": box.messages, "sentitems": box.sent, "archive": []}.get(segments[1])
            if held is None:
                return _error(404, "ErrorItemNotFound")
            words = query.get("$search", "").strip('"').lower()
            floor = re.search(r"receivedDateTime ge (\S+)", query.get("$filter", ""))
            found = [
                m
                for m in held
                if not m.get("isDraft")
                and (not words or words in json.dumps(m).lower())
                and (floor is None or str(m["receivedDateTime"]) >= floor.group(1)[:19])
                and ("isRead eq false" not in query.get("$filter", "") or not m.get("isRead"))
            ]
            found.sort(key=lambda m: str(m["receivedDateTime"]), reverse=True)
            return self._page(request, query, found)
        if len(segments) == 3 and segments[0] == "messages" and segments[2] == "attachments":
            held_files = box.attachments.get(segments[1], {}).values()
            fields = ("@odata.type", "id", *query.get("$select", "").split(","))
            return _json(200, {"value": [{k: v for k, v in a.items() if k in fields} for a in held_files]})
        if len(segments) == 2 and segments[0] == "messages" and "toRecipients" in query.get("$select", ""):
            one = next((m for m in box.messages + box.sent if m["id"] == segments[1]), None)
            return _json(200, one) if one else _error(404, "ErrorItemNotFound")
        return None

    # ─────────────────────────── stage 4 ───────────────────────────

    def _stage_4(
        self, request: httpx.Request, token: str, owner: str, path: str, query: dict[str, str]
    ) -> httpx.Response:
        method = request.method
        if path == "/me" and method == "GET":
            return _json(200, {"id": IDS.get(owner), "userPrincipalName": owner, "mail": owner})
        if path.startswith("/sites/"):
            return self._site(request, token, path, query)
        if path.startswith("/users/"):
            who, _, rest = path.removeprefix("/users/").partition("/")
            target, path = who.lower(), "/me/" + rest
            if target not in RIGHTS.get(owner, {owner}):
                return _error(403, "ErrorAccessDenied")
        else:
            target = owner
        if method != "GET" and token == STAGE_3:
            return _error(403, "ErrorAccessDenied")
        box = self.mailboxes.setdefault(target, Mailbox())
        segments = path.removeprefix("/me/").split("/")
        body: dict[str, Any] = json.loads(request.content) if request.content and method != "PUT" else {}

        if segments == ["messages"] and method == "POST":
            made = _message(
                self.next_id("draft"),
                datetime.now(UTC),
                target,
                [a["emailAddress"]["address"] for a in body.get("toRecipients", [])],
                body.get("subject", ""),
                str(body.get("body", {}).get("content", ""))[:255],
                id=self.next_id("d"),
                draft=True,
                cc=[a["emailAddress"]["address"] for a in body.get("ccRecipients", [])],
            )
            made["singleValueExtendedProperties"] = body.get("singleValueExtendedProperties", [])
            made["hasAttachments"] = False
            made["body"] = body.get("body", {})
            box.messages.append(made)
            return _json(201, made)
        if segments == ["messages"] and method == "GET" and "$filter" in query:
            return self._page(request, query, self._by_key(box.messages + box.sent, query["$filter"]))
        if segments == ["mailFolders", "sentitems", "messages"] and method == "GET":
            return self._page(request, query, self._by_key(box.sent, query.get("$filter", "")))
        if len(segments) == 2 and segments[0] == "messages" and method == "GET":
            found = next((m for m in box.messages + box.sent if m["id"] == segments[1]), None)
            return _json(200, found) if found else _error(404, "ErrorItemNotFound")
        if len(segments) == 2 and segments[0] == "messages" and method == "PATCH":
            held = next((m for m in box.messages if m["id"] == segments[1]), None)
            if held is None:
                return _error(404, "ErrorItemNotFound")
            held.update({k: v for k, v in body.items() if k != "singleValueExtendedProperties"})
            held["singleValueExtendedProperties"] = [
                *held.get("singleValueExtendedProperties", []),
                *body.get("singleValueExtendedProperties", []),
            ]
            return _json(200, held)
        if len(segments) == 3 and segments[0] == "messages" and segments[2] == "createReply" and method == "POST":
            original = next((m for m in box.messages + box.sent if m["id"] == segments[1]), None)
            if original is None:
                return _error(404, "ErrorItemNotFound")
            quoted = str(original.get("body", {}).get("content", ""))
            reply = {
                **_message(
                    original["conversationId"],
                    datetime.now(UTC),
                    target,
                    [],
                    f"RE: {original['subject']}",
                    "",
                    id=self.next_id("d"),
                    draft=True,
                ),
                "toRecipients": original.get("replyTo") or [original["from"]],
                "hasAttachments": False,
                "body": {
                    "contentType": "html",
                    "content": f"<html><body><hr><blockquote>{quoted}</blockquote></body></html>",
                },
                **body.get("message", {}),
            }
            box.messages.append(reply)
            return _json(201, reply)
        if len(segments) == 3 and segments[0] == "messages" and segments[2] == "send" and method == "POST":
            draft = next((m for m in box.messages if m["id"] == segments[1] and m.get("isDraft")), None)
            if draft is None:
                return _error(404, "ErrorItemNotFound")
            box.messages.remove(draft)
            box.sent.append({**draft, "id": self.next_id("s"), "isDraft": False})
            return httpx.Response(202)
        if len(segments) == 4 and segments[0] == "messages" and segments[2] == "attachments" and method == "GET":
            found = box.attachments.get(segments[1], {}).get(segments[3])
            return _json(200, found) if found else _error(404, "ErrorItemNotFound")
        if segments == ["events"] and method == "POST":
            twin = next(
                (
                    e
                    for e in box.events
                    if body.get("transactionId") and e.get("transactionId") == body["transactionId"]
                ),
                None,
            )
            if twin is not None:
                return _json(201, twin)
            event = {
                "id": self.next_id("ev"),
                "isOrganizer": True,
                "isCancelled": False,
                "isAllDay": False,
                "organizer": _who(target),
                **body,
            }
            box.events.append(event)
            return _json(201, event)
        if len(segments) == 2 and segments[0] == "events" and method == "PATCH":
            current = next((e for e in box.events if e["id"] == segments[1]), None)
            if current is None:
                return _error(404, "ErrorItemNotFound")
            current.update(body)
            return _json(200, current)
        return _error(404, "UnknownPath")

    # ─────────────────────────── stage 5 ───────────────────────────

    def _teams(self, request: httpx.Request, token: str, owner: str, path: str) -> httpx.Response:
        method = request.method
        box = self.mailboxes.setdefault(owner, Mailbox())
        if method != "GET" and token in (STAGE_3, STAGE_4):
            return _error(403, "Forbidden")  # Chat.Create and ChatMessage.Send are not consented
        if path == "/chats" and method == "POST":
            body = json.loads(request.content or b"{}")
            people: list[str] = []
            for member in body.get("members", []):
                match = _BIND.match(str(member.get("user@odata.bind", "")))
                key = match.group(1).replace("''", "'").lower() if match else ""
                address = next((a for a, i in IDS.items() if key in (i, a)), None)
                if address is None:
                    return _error(404, "NotFound")  # not a user of this directory
                people.append(address)
            if body.get("chatType") != "oneOnOne" or len(set(people)) != 2:
                return _error(400, "BadRequest")
            if owner not in people:
                return _error(403, "Forbidden")  # the person creating the chat is one of its members
            pair = set(people)
            existing = next(
                (c for c in box.chats if c["chatType"] == "oneOnOne" and {m["email"] for m in c["members"]} == pair),
                None,
            )
            if existing is None:
                existing = _chat(f"19:{self.next_id('chat')}@unq.gbl.spaces", "oneOnOne", sorted(people), self.now)
                box.chats.append(existing)
                box.chat_messages[existing["id"]] = []
            return _json(201, {k: v for k, v in existing.items() if k != "members"})
        chat_id, _, rest = path.removeprefix("/chats/").partition("/")
        chat = next((c for c in box.chats if c["id"] == chat_id), None)
        if chat is None:
            return _error(404, "NotFound")
        if rest == "members" and method == "GET":
            members = [
                {
                    "@odata.type": "#microsoft.graph.aadUserConversationMember",
                    "id": f"m-{m['userId']}",
                    "roles": ["owner"],
                    "displayName": m["displayName"],
                    "userId": m["userId"],
                    "email": m["email"],
                    "tenantId": TENANTS.get(m["email"], TENANT),
                }
                for m in chat["members"]
            ]
            return _json(200, {"value": members})
        if rest == "messages" and method == "GET":
            messages = sorted(box.chat_messages[chat_id], key=lambda m: str(m["createdDateTime"]), reverse=True)
            return self._page(request, dict(request.url.params), messages)
        if rest == "messages" and method == "POST":
            body = json.loads(request.content or b"{}")
            self.counter += 1
            message = _chat_message(self.now + timedelta(seconds=self.counter), owner, "")
            message.update(
                id=self.next_id("cm"),
                body=body.get("body", {}),
                attachments=[],
                mentions=body.get("mentions", []),
                chatId=chat_id,
            )
            box.chat_messages[chat_id].append(message)
            return _json(201, message)
        return _error(404, "UnknownPath")

    def chat_messages_to(self, address: str, sender: str = CAMILLE) -> list[dict[str, Any]]:
        """The messages `sender` wrote in their one-to-one chat with `address`, for the tests and the evals."""
        box = self.mailboxes[sender]
        chat = next(
            (c for c in box.chats if c["chatType"] == "oneOnOne" and address in {m["email"] for m in c["members"]}),
            None,
        )
        if chat is None:
            return []
        return [
            m
            for m in box.chat_messages.get(chat["id"], [])
            if m.get("messageType") == "message" and (m.get("from") or {}).get("user", {}).get("id") == IDS[sender]
        ]

    @staticmethod
    def _by_key(messages: list[dict[str, Any]], filter_: str) -> list[dict[str, Any]]:
        match = re.search(r"ep/id eq '([^']+)' and ep/value eq '([^']+)'", filter_)
        if match is None:
            return []
        wanted = {"id": match.group(1), "value": match.group(2)}
        return [
            m
            for m in messages
            if any(
                p.get("id") == wanted["id"] and p.get("value") == wanted["value"]
                for p in m.get("singleValueExtendedProperties", [])
            )
        ]

    def _site(self, request: httpx.Request, token: str, path: str, query: dict[str, str]) -> httpx.Response:
        site, _, rest = path.removeprefix("/sites/").partition("/drive/root:")
        if site != SITE or token == STAGE_3:
            return _error(403, "accessDenied")  # Sites.Selected: only a site granted to the application
        files = self.sites[site]
        if rest.endswith(":/content") and request.method == "PUT":
            name = rest.removesuffix(":/content").lstrip("/")
            if name in files and query.get("@microsoft.graph.conflictBehavior") == "fail":
                return _error(409, "nameAlreadyExists")
            item = {
                "id": self.next_id("item"),
                "name": name.rsplit("/", 1)[-1],
                "size": len(request.content),
                "webUrl": f"https://{DOMAIN}/sites/finance/Shared%20Documents/{name}",
                "content": request.content,
            }
            files[name] = item
            return _json(201, {k: v for k, v in item.items() if k != "content"})
        if request.method == "GET":
            existing = files.get(rest.lstrip("/"))
            if existing is None:
                return _error(404, "itemNotFound")
            return _json(200, {k: v for k, v in existing.items() if k != "content"})
        return _error(404, "UnknownPath")

    @staticmethod
    def _calendar(mailbox: Mailbox, query: dict[str, str]) -> list[dict[str, Any]]:
        low, high = query.get("startDateTime", ""), query.get("endDateTime", "")
        if not low or not high:
            return []

        def moment(value: str) -> datetime:
            return datetime.fromisoformat(value.replace("Z", "+00:00").replace(".0000000", ""))

        start, end = moment(low), moment(high)
        found = [
            e
            for e in mailbox.events
            if moment(e["start"]["dateTime"]).replace(tzinfo=UTC) < end
            and moment(e["end"]["dateTime"]).replace(tzinfo=UTC) > start
        ]
        return sorted(found, key=lambda e: str(e["start"]["dateTime"]))

    @staticmethod
    def _search(mailbox: Mailbox, search: str) -> list[dict[str, Any]]:
        match = _SEARCH.match(search)
        if match is None:
            return []
        address = match.group(1).lower()
        found = [m for m in mailbox.messages if address in json.dumps(m).lower()]  # fuzzy, as KQL can be
        return sorted(found, key=lambda m: str(m["receivedDateTime"]), reverse=True)

    @staticmethod
    def _page(request: httpx.Request, query: dict[str, str], items: list[dict[str, Any]]) -> httpx.Response:
        top = int(query.get("$top", "10"))
        skip = int(query.get("$skiptoken", "0"))
        body: dict[str, Any] = {"value": items[skip : skip + top]}
        if skip + top < len(items):
            body["@odata.nextLink"] = str(request.url.copy_merge_params({"$skiptoken": str(skip + top)}))
        return _json(200, body)
