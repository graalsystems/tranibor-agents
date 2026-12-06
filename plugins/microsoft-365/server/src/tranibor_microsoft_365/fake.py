# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Microsoft Graph, served as an `httpx` transport (`M365_FAKE=1`).

It answers the four reads the server makes (`/me/calendarView`, `/me/messages`, `/me/chats`,
`/me/chats/{id}/messages`) and the stage-4 writes (drafts, their sending, events, attachments copied to a
SharePoint site) for a small tenant, `example.test`, seeded relative to the hour it starts:

- `camille.martin@example.test`, whose data it serves for any token;
- `alex.durand@example.test`, with whom Camille has two one-to-one meetings, a meeting of three, a mail
  thread, a one-to-one chat and a group chat;
- `sam.petit@example.test`, a third person: a one-to-one meeting with Camille, a mail about Alex that
  Alex never received, and a group chat without Alex.

Tokens it treats specially: `fake-expired` is refused (401), `fake-calendar-only` reads the calendar
but is refused mail and chats (403, a tenant that consented to `Calendars.Read` only); `fake:<address>`
reads the mailbox of `<address>`, empty for anyone but Camille; `fake-read-only` is a stage-3 tenant: every
write answers 403. Like Graph, its `$search` is fuzzy: it
also matches an address written in a message's text, which the server must not return.
"""

from __future__ import annotations

import base64
import itertools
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
SHARED = f"adv@{DOMAIN}"
CUSTOMER = "orders@boreal-conseil.example"
NAMES = {
    CAMILLE: "Camille Martin",
    ALEX: "Alex Durand",
    SAM: "Sam Petit",
    ROOM: "Room River",
    SHARED: "Sales administration",
    CUSTOMER: "Boréal Conseil",
}
IDS = {CAMILLE: "u-camille", ALEX: "u-alex", SAM: "u-sam"}
EXPIRED = "fake-expired"
CALENDAR_ONLY = "fake-calendar-only"
READ_ONLY = "fake-read-only"
#: Whose mailbox and calendar each person may reach besides their own (Exchange's delegations).
DELEGATIONS = {CAMILLE: frozenset({SHARED, ALEX})}
#: The customer's purchase order, attached to its mail: the bytes a copy to a site must carry.
ORDER_PDF = b"%PDF-1.4\n% Boreal Conseil, purchase order PO-2026-118 (fake)\n"
ORDER_MESSAGE = "m-boreal-order"
SHARED_ORDER_MESSAGE = "m-adv-boreal-order"
HOST = "example.sharepoint.com"
SITES = {
    "finance": f"{HOST},6f1d6c1e-6f4e-4c55-9b7e-0d6f5a1c2b3d,2b8e0b1a-3c4d-4e5f-8a9b-0c1d2e3f4a5b",
    "legal": f"{HOST},7a2e7d2f-7a5f-4d66-8c8f-1e7a6b2d3c4e,3c9f1c2b-4d5e-4f60-9bac-1d2e3f4a5b6c",
}
#: The sites the application was granted (`Sites.Selected`): the others answer 403.
GRANTED_SITES = frozenset({"finance"})
_SEARCH = re.compile(r'^"participants:([^"]+)"$')
_MARK_FILTER = re.compile(
    r"^singleValueExtendedProperties/Any\(ep: ep/id eq '((?:[^']|'')*)' and ep/value eq '((?:[^']|'')*)'\)$"
)
_EXPAND = re.compile(r"^singleValueExtendedProperties\(\$filter=id eq '((?:[^']|'')*)'\)$")
_BASE = re.compile(r"^/(?:me|users/([^/]+))(/.*)$")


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
        "showAs": "busy",
        "categories": ["Customer"] if "visit" in subject.lower() else [],
        "location": {"displayName": "Room River" if resources else ""},
        "webLink": f"https://outlook.office365.com/calendar/item/{int(start.timestamp())}",
        "bodyPreview": f"Agenda of {subject}: " + "the points to go through, one by one. " * 12,
        "body": {"contentType": "html", "content": "<p>Never asked for: the body of an event.</p>"},
        "attachments": [{"id": "ev-att", "name": "secret-slides.pptx"}],
    }


def _message(
    conversation: str, received: datetime, sender: str, to: list[str], subject: str, preview: str, **extra: Any
) -> dict[str, Any]:
    return {
        "id": f"m-{conversation}-{int(received.timestamp())}",
        "conversationId": conversation,
        "subject": subject,
        "receivedDateTime": _at(received),
        "from": _who(sender),
        "sender": _who(sender),
        "toRecipients": [_who(a) for a in to],
        "ccRecipients": [_who(a) for a in extra.pop("cc", [])],
        "bccRecipients": [],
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


def _attachment(attachment_id: str, kind: str, name: str, content: bytes, size: int | None = None) -> dict[str, Any]:
    found: dict[str, Any] = {
        "@odata.type": f"#microsoft.graph.{kind}Attachment",
        "id": attachment_id,
        "name": name,
        "contentType": "application/pdf" if name.endswith(".pdf") else "message/rfc822",
        "size": len(content) if size is None else size,
        "isInline": False,
    }
    if kind == "file":
        found["contentBytes"] = base64.b64encode(content).decode()
    return found


def _order(message_id: str, received: datetime, to: str) -> dict[str, Any]:
    return {
        **_message(
            "conv-boreal-order",
            received,
            CUSTOMER,
            [to],
            "Purchase order PO-2026-118",
            "Please find our purchase order attached.",
        ),
        "id": message_id,
        "attachments": [
            _attachment("att-order-pdf", "file", "PO-2026-118.pdf", ORDER_PDF),
            _attachment("att-forwarded", "item", "Earlier exchange", b""),
            _attachment("att-scan", "file", "scan-archive.pdf", b"%PDF-1.4 big", size=40 * 1024 * 1024),
        ],
    }


@dataclass
class Mailbox:
    events: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    chats: list[dict[str, Any]] = field(default_factory=list)
    chat_messages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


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
            _order(ORDER_MESSAGE, hour - timedelta(hours=6), CAMILLE),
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
    shared = Mailbox(messages=[_order(SHARED_ORDER_MESSAGE, hour - timedelta(hours=6), SHARED)])
    alex = Mailbox(events=[_event("Customer visit", hour + timedelta(days=2), 120, ALEX, [], owner=ALEX)])
    return {CAMILLE: camille, SHARED: shared, ALEX: alex}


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
        #: The drafts sent, as they were when sent.
        self.sent: list[dict[str, Any]] = []
        #: The files copied to a site: (site id, path in its library) -> content.
        self.files: dict[tuple[str, str], bytes] = {}
        #: A tenant that refuses `message` in createReply (Graph documents its body only).
        self.reply_takes_no_message = False
        self._ids = itertools.count(1)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method not in ("GET", "POST", "PATCH", "PUT", "DELETE") or not str(request.url).startswith(
            GRAPH_URL + "/"
        ):
            return _error(400, "BadRequest")
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not token or token == EXPIRED:
            return _error(401, "InvalidAuthenticationToken")
        person = (token.removeprefix("fake:") if token.startswith("fake:") else CAMILLE).lower()
        path = unquote(request.url.path).removeprefix("/v1.0")
        query = dict(request.url.params)
        if request.method != "GET" and token in (CALENDAR_ONLY, READ_ONLY):
            return _error(403, "ErrorAccessDenied")
        if path.startswith("/sites/"):
            return self._sites(request, path, query)
        based = _BASE.match(path)
        if based is None:
            return _error(404, "UnknownPath")
        owner = unquote(based.group(1)).lower() if based.group(1) else person
        if owner != person and owner not in DELEGATIONS.get(person, frozenset()):
            return _error(403, "ErrorAccessDenied")
        rest = based.group(2)
        if token == CALENDAR_ONLY and not rest.startswith(("/calendarView", "/events")):
            return _error(403, "ErrorAccessDenied")
        if request.method != "GET" or rest.startswith(("/events", "/messages/")) or "$filter" in query:
            return self._stage_4(request, self.mailboxes.setdefault(owner, Mailbox()), rest, query)
        if rest == "/calendarView":  # the person's calendar, or one delegated to them
            calendar = self.mailboxes.get(owner, Mailbox())
            return self._page(request, query, self._calendar(calendar, query))
        if based.group(1):
            return _error(404, "UnknownPath")  # the mail and chat reads are the person's own
        mailbox = self.mailboxes.get(person, Mailbox())
        path = f"/me{rest}"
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

    # ─────────────────────────── stage 4 ───────────────────────────

    def _new_id(self, prefix: str) -> str:
        return f"{prefix}-{next(self._ids)}"

    @staticmethod
    def _body(request: httpx.Request) -> dict[str, Any]:
        if not request.content:
            return {}
        loaded = json.loads(request.content)
        return loaded if isinstance(loaded, dict) else {}

    @staticmethod
    def _shown(item: dict[str, Any], query: dict[str, str]) -> dict[str, Any]:
        """What Graph returns of an item: its extended properties only under `$expand`, filtered."""
        shown = {k: v for k, v in item.items() if k not in ("singleValueExtendedProperties", "attachments")}
        expand = _EXPAND.match(query.get("$expand", ""))
        if expand is not None:
            wanted = expand.group(1).replace("''", "'")
            shown["singleValueExtendedProperties"] = [
                p for p in item.get("singleValueExtendedProperties") or [] if p.get("id") == wanted
            ]
        return shown

    def _marked(self, items: list[dict[str, Any]], query: dict[str, str]) -> httpx.Response:
        match = _MARK_FILTER.match(query.get("$filter", ""))
        if match is None:
            return _error(400, "BadRequest")
        prop, value = (g.replace("''", "'") for g in match.groups())
        found = [
            i
            for i in items
            if any(
                p.get("id") == prop and p.get("value") == value for p in i.get("singleValueExtendedProperties") or []
            )
        ]
        return _json(200, {"value": [self._shown(i, {}) for i in found[: int(query.get("$top", "10"))]]})

    def _stage_4(self, request: httpx.Request, mailbox: Mailbox, rest: str, query: dict[str, str]) -> httpx.Response:
        method, body = request.method, self._body(request)
        parts = rest.strip("/").split("/")
        if parts[0] == "messages":
            return self._mail(request, mailbox, parts[1:], query, body)
        if parts[0] == "events":
            if len(parts) == 1 and method == "GET":
                return self._marked(mailbox.events, query)
            if len(parts) == 1 and method == "POST":
                event = {
                    **body,
                    "id": self._new_id("AAMk-event"),
                    "webLink": "https://outlook.office365.com/calendar/item/fake",
                    "isCancelled": False,
                    "isOrganizer": True,
                }
                mailbox.events.append(event)
                return _json(201, self._shown(event, {}))
            found: dict[str, Any] | None = (
                next((e for e in mailbox.events if e["id"] == parts[1]), None) if len(parts) == 2 else None
            )
            if found is None:
                return _error(404, "ErrorItemNotFound")
            if method == "GET":
                return _json(200, self._shown(found, query))
            if method == "PATCH":
                found.update(body)
                return _json(200, self._shown(found, {}))
            if method == "DELETE":
                mailbox.events.remove(found)
                return httpx.Response(204)
        return _error(404, "UnknownPath")

    def _mail(
        self,
        request: httpx.Request,
        mailbox: Mailbox,
        parts: list[str],
        query: dict[str, str],
        body: dict[str, Any],
    ) -> httpx.Response:
        method = request.method
        if not parts:
            if method == "GET":
                return self._marked(mailbox.messages, query)
            if method == "POST":
                return _json(201, self._shown(self._draft(mailbox, body, f"conv-{next(self._ids)}"), {}))
            return _error(405, "MethodNotAllowed")
        message = next((m for m in mailbox.messages if m["id"] == parts[0]), None)
        if message is None:
            return _error(404, "ErrorItemNotFound")
        action = parts[1] if len(parts) > 1 else None
        if action is None and method == "GET":
            return _json(200, self._shown(message, query))
        if action is None and method == "PATCH":
            message.update(body)
            return _json(200, self._shown(message, {}))
        if action == "createReply" and method == "POST":
            if body and self.reply_takes_no_message:
                return _error(400, "ErrorInvalidRequest")
            asked = body.get("message")
            given: dict[str, Any] = asked if isinstance(asked, dict) else {}
            reply = {
                "subject": f"RE: {message['subject']}",
                "toRecipients": [message["from"]],
                **given,
            }
            return _json(201, self._shown(self._draft(mailbox, reply, str(message["conversationId"])), {}))
        if action == "send" and method == "POST":
            if not message.get("isDraft"):
                return _error(400, "ErrorInvalidOperation")
            message["isDraft"] = False
            message["sentDateTime"] = _at(self.now)
            self.sent.append(json.loads(json.dumps(message)))
            return httpx.Response(202)
        if action == "attachments" and method == "GET":
            attachments = message.get("attachments") or []
            if len(parts) == 2:
                listed = [{k: v for k, v in a.items() if k != "contentBytes"} for a in attachments]
                return _json(200, {"value": listed})
            found = next((a for a in attachments if a["id"] == parts[2]), None)
            if found is None:
                return _error(404, "ErrorItemNotFound")
            if query.get("$select"):
                return _json(200, {k: v for k, v in found.items() if k != "contentBytes"})
            return _json(200, found)
        return _error(404, "UnknownPath")

    def _draft(self, mailbox: Mailbox, given: dict[str, Any], conversation: str) -> dict[str, Any]:
        draft_id = self._new_id("AAkALgDraft")
        draft: dict[str, Any] = {
            "subject": "",
            "toRecipients": [],
            "ccRecipients": [],
            "bccRecipients": [],
            "body": {"contentType": "text", "content": ""},
            **given,
            "id": draft_id,
            "conversationId": conversation,
            "isDraft": True,
            "receivedDateTime": _at(self.now),
            "webLink": f"https://outlook.office365.com/owa/?ItemID={draft_id}&exvsurl=1&viewmodel=ReadMessageItem",
        }
        mailbox.messages.append(draft)
        return draft

    def _sites(self, request: httpx.Request, path: str, query: dict[str, str]) -> httpx.Response:
        spec, _, rest = path.removeprefix("/sites/").partition("/drive/")
        name = next((n for n, site_id in SITES.items() if spec in (site_id, f"{HOST}:/sites/{n}")), None)
        if name is None:
            return _error(404, "itemNotFound")
        if name not in GRANTED_SITES:
            return _error(403, "accessDenied")
        site_id = SITES[name]
        if not rest and request.method == "GET":
            return _json(200, {"id": site_id, "webUrl": f"https://{HOST}/sites/{name}", "displayName": name.title()})
        if request.method == "PUT" and rest.startswith("root:/") and rest.endswith(":/content"):
            where = rest.removeprefix("root:/").removesuffix(":/content")
            if (site_id, where) in self.files and query.get("@microsoft.graph.conflictBehavior") == "fail":
                return _error(409, "nameAlreadyExists")
            self.files[(site_id, where)] = request.content
            return _json(
                201,
                {
                    "id": f"01ITEM{len(self.files):04d}",
                    "name": where.rsplit("/", 1)[-1],
                    "size": len(request.content),
                    "webUrl": f"https://{HOST}/sites/{name}/Shared%20Documents/{where}",
                },
            )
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
