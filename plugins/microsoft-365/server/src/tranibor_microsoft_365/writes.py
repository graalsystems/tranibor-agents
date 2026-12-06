# SPDX-License-Identifier: Apache-2.0
"""Stage 4: the writes, still as the person a call is made for (delegated permissions only).

Each write is a declared operation of `servers/microsoft-365.yaml`, and the rules that hold whatever the
call are here:

- **Idempotence.** Every write takes `action_key`, the platform's key for one governed action (the agent
  never fills it); a write without one is refused. The same key with the same call returns the first
  result and writes nothing; the same key with another call is a `conflict`. The memory lives in the
  process, and a write that failed is not remembered, so a retry runs it again. A draft and an event also
  carry the key's mark in a single-value extended property (never shown to anyone), so a replay after a
  restart finds what the first call created instead of creating a second one. A sent draft is no longer
  a draft, so a second `send_draft` is a `conflict`, never a second mail; a file is copied with
  `conflictBehavior=fail`, so a second copy is a `conflict`, never an overwrite.
- **Whose mailbox, whose calendar.** The person's own (`me`), or a shared or delegated one they have
  rights on (`mailbox`, `calendar_owner`): Microsoft 365 decides, the server asks nothing more of it.
  `send_draft` sends from the person's own mailbox only: a draft in a shared mailbox is sent by a person,
  from Outlook.
- **No bank detail.** A draft, an event or a mail sent never carries an IBAN (one that passes the IBAN
  checksum, in any subject, body or location): a bank detail is written by a person, never by an agent.
- **Content is sanitised.** An HTML body keeps formatting tags only: no script, style, image, form,
  frame, nor any attribute but the `https:` or `mailto:` link of an anchor; nothing remote is fetched.
- **Bounded.** At most 20 recipients or attendees, a 255-character subject, a 20 000-character body, an
  event of at most 31 days, an attachment of at most 25 MiB.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import html
import json
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from pydantic import BaseModel

from .errors import Failure, invalid
from .graph import Graph
from .tools import SOURCE, address_of, base_of, graph_moment, iso, owner_of, parse_moment

#: The property set (a GUID of this plugin's own) of the extended property that marks what a write created.
PROPERTY_SET = "{33fc0c5f-f0e0-4a75-9baf-1057ce0ed586}"
ACTION_PROPERTY = f"String {PROPERTY_SET} Name tranibor-action"
IMMUTABLE_IDS = {"Prefer": 'IdType="ImmutableId"'}
UTC_PREFERENCE = {"Prefer": 'outlook.timezone="UTC"'}
MAX_RECIPIENTS = 20
SUBJECT_MAX = 255
BODY_MAX = 20_000
LOCATION_MAX = 255
MAX_EVENT_SPAN = timedelta(days=31)
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_ATTACHMENTS_LISTED = 20
FILE_NAME_MAX = 200
FOLDER_DEPTH = 8
#: How many governed writes one process remembers.
MEMORY = 1024

_KEY = re.compile(r"^[\x21-\x7e]{1,200}$")
#: A Graph id (immutable ids included): base64, URL-safe or not.
_GRAPH_ID = re.compile(r"^[A-Za-z0-9+/=_-]{1,512}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SITE_ID = re.compile(r"^[A-Za-z0-9-]{1,63}\.sharepoint\.com,[0-9a-fA-F-]{36},[0-9a-fA-F-]{36}$")
_SITE_PATH = re.compile(r"^([A-Za-z0-9-]{1,63}\.sharepoint\.com):?(/(?:sites|teams)/[A-Za-z0-9._-]{1,100})/?$")
#: What SharePoint refuses in a file or folder name, and what this server refuses besides (control chars).
_UNSAFE_NAME = re.compile(r'["*:<>?/\\|#%\x00-\x1f]')
EventChange = Literal["subject", "start", "end", "location", "body", "body_type", "attendees"]
EVENT_CHANGES: frozenset[str] = frozenset({"subject", "start", "end", "location", "body", "body_type", "attendees"})

# ─────────────────────────── bank details ───────────────────────────

#: The length of an IBAN by country (the IBAN registry): a candidate is checked at its country's length only.
_IBAN_REGISTRY = (
    "AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DK18 DO28 EE20 EG29 "
    "ES24 FI18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 "
    "LB28 LC32 LI21 LT20 LU20 LV21 MC27 MD24 ME22 MK19 MR27 MT31 MU30 NL18 NO15 PK24 PL28 PS29 PT25 QA29 "
    "RO24 RS22 SA24 SC31 SE24 SI19 SK24 SM27 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20"
)
IBAN_LENGTHS = {entry[:2]: int(entry[2:]) for entry in _IBAN_REGISTRY.split()}
_IBAN_CANDIDATE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?:[ -]?[A-Za-z0-9]){11,30}")


def _iban_valid(candidate: str) -> bool:
    compact = re.sub(r"[ -]", "", candidate).upper()
    length = IBAN_LENGTHS.get(compact[:2])
    if length is None or len(compact) < length:
        return False
    iban = compact[:length]
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


def has_iban(text: str | None) -> bool:
    """`text` carries an IBAN: a candidate of IBAN shape, at its country's length, whose checksum holds."""
    if not text:
        return False
    plain = html.unescape(re.sub(r"<[^>]*>", " ", text))
    return any(_iban_valid(m.group(0)) for source in (text, plain) for m in _IBAN_CANDIDATE.finditer(source))


def refuse_bank_details(*texts: str | None) -> None:
    if any(has_iban(text) for text in texts):
        raise invalid(
            "the text carries a bank account number (an IBAN): this server never writes nor sends a bank detail; "
            "a person writes it"
        )


# ─────────────────────────── HTML ───────────────────────────

_ALLOWED_TAGS = frozenset(
    {"p", "br", "b", "strong", "i", "em", "u", "s", "ul", "ol", "li", "h1", "h2", "h3", "h4", "blockquote", "pre"}
    | {"code", "table", "thead", "tbody", "tr", "td", "th", "hr", "span", "div", "a"}
)
_VOID_TAGS = frozenset({"br", "hr"})
#: Dropped with everything they hold.
_DROPPED_TAGS = frozenset(
    {"script", "style", "head", "title", "template", "noscript", "iframe", "object", "embed", "svg", "math"}
    | {"form", "textarea", "select", "button", "frameset", "frame", "applet"}
)


class _Sanitiser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipping = 0

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], close: bool) -> None:
        if tag in _DROPPED_TAGS:
            if not close:
                self.skipping += 1
            return
        if self.skipping or tag not in _ALLOWED_TAGS:
            return
        if tag == "a":
            href = next((v for k, v in attrs if k == "href" and v), None)
            if href is not None and urlsplit(href.strip()).scheme.lower() in ("https", "mailto"):
                self.out.append(f'<a href="{html.escape(href.strip(), quote=True)}">')
                return
            self.out.append("<a>")
            return
        self.out.append(f"<{tag}>")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, close=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, close=True)

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROPPED_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif not self.skipping and tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.out.append(html.escape(data, quote=False))


def sanitise_html(markup: str) -> str:
    """Formatting tags only: no script, style, image, form nor frame, no attribute but a safe link's href."""
    parser = _Sanitiser()
    parser.feed(markup)
    parser.close()
    return "".join(parser.out).strip()


# ─────────────────────────── arguments ───────────────────────────


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    if value is None:
        if required:
            raise invalid(f"`{name}` is required")
        return ""
    if not isinstance(value, str):
        raise invalid(f"`{name}` is a text")
    text = value.strip()
    if required and not text:
        raise invalid(f"`{name}` is required")
    if len(text) > limit:
        raise invalid(f"`{name}` is at most {limit} characters ({len(text)} given)")
    if _CONTROL.search(text):
        raise invalid(f"`{name}` carries a control character")
    return text


def _line(value: Any, name: str, limit: int, *, required: bool = True) -> str:
    text = _text(value, name, limit, required=required)
    if "\n" in text or "\r" in text:
        raise invalid(f"`{name}` is one line")
    return text


def _body(value: Any, body_type: Any) -> tuple[str, Literal["text", "html"]]:
    if body_type not in ("text", "html"):
        raise invalid("`body_type` is `text` or `html`")
    text = _text(value, "body", BODY_MAX, required=False)
    if body_type == "html":
        return sanitise_html(text), "html"
    return text, "text"


def _addresses(values: Any, name: str) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        raise invalid(f"`{name}` is a list of addresses")
    found: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise invalid(f"`{name}` is a list of addresses")
        address = address_of(value, name)
        if address not in found:
            found.append(address)
    return found


def _graph_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _GRAPH_ID.match(value.strip()):
        raise invalid(f"`{name}` is a Microsoft Graph id")
    return value.strip()


def _segment(value: str) -> str:
    return quote(value, safe="")


def _file_name(value: Any, name: str = "file_name") -> str:
    text = _line(value, name, FILE_NAME_MAX)
    if _UNSAFE_NAME.search(text) or text in (".", "..") or text.endswith((".", " ")) or text.startswith(" "):
        raise invalid(f'`{name}` is a file name without " * : < > ? / \\ | # % nor a trailing dot')
    return text


def _folder(value: Any) -> list[str]:
    text = _line(value, "folder", 400, required=False).strip("/")
    if not text:
        return []
    segments = [s.strip() for s in text.split("/")]
    if len(segments) > FOLDER_DEPTH:
        raise invalid(f"`folder` is at most {FOLDER_DEPTH} levels deep")
    return [_file_name(s, "folder") for s in segments]


def _site(value: Any) -> str:
    """The site as Graph addresses it: `<host>,<site guid>,<web guid>` or `<host>:/sites/<name>`."""
    text = _line(value, "site", 300)
    if text.lower().startswith("https://"):
        parts = urlsplit(text)
        text = f"{parts.hostname}:{parts.path}"
    if _SITE_ID.match(text):
        return quote(text, safe=",")
    found = _SITE_PATH.match(text)
    if found is None:
        raise invalid(
            "`site` is a SharePoint site: its Graph id (<host>,<guid>,<guid>), <host>.sharepoint.com:/sites/<name> "
            "or its https:// address"
        )
    return f"{found.group(1).lower()}:{found.group(2)}"


def _graph_slot(moment: datetime) -> dict[str, str]:
    return {"dateTime": moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}


def _span(low: datetime, high: datetime) -> None:
    if high <= low:
        raise invalid("`end` is after `start`")
    if high - low > MAX_EVENT_SPAN:
        raise invalid(f"an event lasts at most {MAX_EVENT_SPAN.days} days")


def mark(action_key: str) -> str:
    """The value of the extended property that marks what one governed action created."""
    return hashlib.sha256(action_key.encode()).hexdigest()[:32]


def _recipients(raw: dict[str, Any], key: str) -> list[str]:
    found: list[str] = []
    for item in raw.get(key) or []:
        email = item.get("emailAddress") if isinstance(item, dict) else None
        address = email.get("address") if isinstance(email, dict) else None
        if isinstance(address, str) and address:
            found.append(address.lower())
    return found


def _str(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) else None


# ─────────────────────────── results ───────────────────────────


class Draft(BaseModel):
    source: str = SOURCE
    as_of: str
    #: Graph's immutable id of the draft: what `send_draft` takes.
    draft_id: str
    #: Where a person opens the draft in Outlook on the web.
    web_link: str | None
    #: `me`, or the shared or delegated mailbox the draft is in.
    mailbox: str
    subject: str | None
    to: list[str]
    cc: list[str]
    reply_to_message_id: str | None
    #: False when the action's draft already existed (a replay): nothing was written.
    created: bool


class Sent(BaseModel):
    source: str = SOURCE
    as_of: str
    draft_id: str
    subject: str | None
    to: list[str]
    cc: list[str]
    bcc_count: int
    sent: bool


class EventWritten(BaseModel):
    source: str = SOURCE
    as_of: str
    event_id: str
    web_link: str | None
    #: `me`, or the delegated calendar's owner.
    calendar_owner: str
    subject: str | None
    start: str | None
    end: str | None
    attendees: list[str]
    #: False when the action's event already existed (a replay): nothing was written.
    created: bool


class EventUpdated(BaseModel):
    source: str = SOURCE
    as_of: str
    event_id: str
    web_link: str | None
    calendar_owner: str
    changed: list[str]
    #: The values the change replaced, in `update_event`'s own `changes` shape: its compensation.
    previous: dict[str, Any]
    subject: str | None
    start: str | None
    end: str | None


class EventDeleted(BaseModel):
    source: str = SOURCE
    as_of: str
    event_id: str
    calendar_owner: str
    subject: str | None
    deleted: bool


class AttachmentInfo(BaseModel):
    id: str
    name: str | None
    size: int | None
    content_type: str | None
    #: `file` (copyable to a site), `item` (an attached mail or event) or `reference` (a link to a file).
    kind: Literal["file", "item", "reference", "unknown"]
    is_inline: bool


class Attachments(BaseModel):
    source: str = SOURCE
    as_of: str
    message_id: str
    mailbox: str
    attachments: list[AttachmentInfo]
    truncated: bool


class SavedFile(BaseModel):
    source: str = SOURCE
    as_of: str
    item_id: str
    name: str
    size: int
    web_url: str | None
    site_id: str
    site_web_url: str | None
    folder: str
    message_id: str
    attachment_id: str


_KINDS: dict[str, Literal["file", "item", "reference"]] = {
    "#microsoft.graph.fileAttachment": "file",
    "#microsoft.graph.itemAttachment": "item",
    "#microsoft.graph.referenceAttachment": "reference",
}


@dataclass
class _Done:
    operation: str
    fingerprint: str
    result: BaseModel


class Writes:
    def __init__(self, graph: Graph, clock: Callable[[], datetime] | None = None) -> None:
        self.graph = graph
        self.clock = clock or (lambda: datetime.now(UTC))
        self._done: OrderedDict[str, _Done] = OrderedDict()
        self._lock = asyncio.Lock()

    def _now(self) -> str:
        return iso(self.clock())

    # ─────────────────────────── the idempotent write ───────────────────────────

    async def _write[R: BaseModel](
        self,
        operation: str,
        action_key: str | None,
        arguments: dict[str, Any],
        perform: Callable[[str], Awaitable[R]],
    ) -> R:
        if action_key is None or not _KEY.match(action_key):
            raise invalid(
                f"{operation} needs an action_key, the platform's idempotency key (1 to 200 visible characters)"
            )
        fingerprint = json.dumps(arguments, sort_keys=True, default=str)
        async with self._lock:
            seen = self._done.get(action_key)
            if seen is not None:
                if (seen.operation, seen.fingerprint) != (operation, fingerprint):
                    raise Failure(
                        "conflict",
                        f"the action_key was already used for another call ({seen.operation}); nothing was written",
                    )
                return copy.deepcopy(seen.result)  # type: ignore[return-value]
            result = await perform(action_key)
            self._done[action_key] = _Done(operation, fingerprint, copy.deepcopy(result))
            while len(self._done) > MEMORY:
                self._done.popitem(last=False)
            return result

    async def _marked(self, token: str, path: str, value: str, select: str) -> dict[str, Any] | None:
        """The item of `path` carrying the mark `value`, if a call before a restart created it."""
        found = await self.graph.get(
            token,
            path,
            {
                "$filter": f"singleValueExtendedProperties/Any(ep: ep/id eq '{ACTION_PROPERTY}' and ep/value eq "
                f"'{value}')",
                "$select": select,
                "$top": "1",
            },
            headers=IMMUTABLE_IDS,
        )
        items = found.get("value")
        return items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None

    # ─────────────────────────── mail ───────────────────────────

    async def create_draft(
        self,
        token: str,
        to: list[str] | None = None,
        subject: str | None = None,
        body: str | None = None,
        body_type: str = "text",
        cc: list[str] | None = None,
        mailbox: str | None = None,
        reply_to_message_id: str | None = None,
        action_key: str | None = None,
    ) -> Draft:
        owner = owner_of(mailbox, "mailbox")
        reply_to = _graph_id(reply_to_message_id, "reply_to_message_id") if reply_to_message_id else None
        title = _line(subject, "subject", SUBJECT_MAX, required=reply_to is None)
        recipients, copied = _addresses(to, "to"), _addresses(cc, "cc")
        if reply_to is None and not recipients:
            raise invalid("a new draft needs `to` (a reply's draft goes to the message's sender by default)")
        if len(recipients) + len(copied) > MAX_RECIPIENTS:
            raise invalid(f"a draft has at most {MAX_RECIPIENTS} recipients")
        content, kind = _body(body, body_type)
        refuse_bank_details(title, content)
        base = base_of(owner)
        arguments = {
            "to": recipients,
            "cc": copied,
            "subject": title,
            "body": content,
            "body_type": kind,
            "mailbox": owner,
            "reply_to_message_id": reply_to,
        }
        select = "id,webLink,subject,toRecipients,ccRecipients"

        async def perform(action_key: str) -> Draft:
            marked = mark(action_key)
            existing = await self._marked(token, f"{base}/messages", marked, select)
            if existing is not None:
                return self._draft(existing, owner, reply_to, created=False)
            message: dict[str, Any] = {
                "body": {"contentType": kind, "content": content},
                "singleValueExtendedProperties": [{"id": ACTION_PROPERTY, "value": marked}],
            }
            if title:
                message["subject"] = title
            if recipients:
                message["toRecipients"] = [{"emailAddress": {"address": a}} for a in recipients]
            if copied:
                message["ccRecipients"] = [{"emailAddress": {"address": a}} for a in copied]
            if reply_to is None:
                draft = await self.graph.send("POST", token, f"{base}/messages", json=message, headers=IMMUTABLE_IDS)
            else:
                draft = await self._reply_draft(token, base, reply_to, message)
            return self._draft(draft, owner, reply_to, created=True)

        return await self._write("create_draft", action_key, arguments, perform)

    async def _reply_draft(self, token: str, base: str, reply_to: str, message: dict[str, Any]) -> dict[str, Any]:
        """createReply with the draft's content in one call; a tenant that refuses `message` there (Graph
        documents its body only) gets a bare reply draft, then an update of its writable properties."""
        create = f"{base}/messages/{_segment(reply_to)}/createReply"
        try:
            return await self.graph.send("POST", token, create, json={"message": message}, headers=IMMUTABLE_IDS)
        except Failure as failure:
            if failure.status != 400:
                raise
        draft = await self.graph.send("POST", token, create, headers=IMMUTABLE_IDS)
        draft_id = _str(draft, "id")
        if not draft_id:
            raise Failure("upstream_error", "Microsoft Graph created a reply draft without an id")
        return await self.graph.send(
            "PATCH", token, f"{base}/messages/{_segment(draft_id)}", json=message, headers=IMMUTABLE_IDS
        )

    def _draft(self, raw: dict[str, Any], owner: str, reply_to: str | None, *, created: bool) -> Draft:
        draft_id = _str(raw, "id")
        if not draft_id:
            raise Failure("upstream_error", "Microsoft Graph answered a draft without an id")
        return Draft(
            as_of=self._now(),
            draft_id=draft_id,
            web_link=_str(raw, "webLink"),
            mailbox=owner,
            subject=_str(raw, "subject"),
            to=_recipients(raw, "toRecipients"),
            cc=_recipients(raw, "ccRecipients"),
            reply_to_message_id=reply_to,
            created=created,
        )

    async def send_draft(self, token: str, draft_id: str, action_key: str | None = None) -> Sent:
        """Sends a draft of the person's own mailbox, once: a message that is no longer a draft is a conflict."""
        identifier = _graph_id(draft_id, "draft_id")
        path = f"/me/messages/{_segment(identifier)}"

        async def perform(_: str) -> Sent:
            raw = await self.graph.get(
                token,
                path,
                {"$select": "id,isDraft,subject,toRecipients,ccRecipients,bccRecipients,body"},
                headers=IMMUTABLE_IDS,
            )
            if raw.get("isDraft") is not True:
                raise Failure("conflict", "this message is not a draft (already sent?): nothing was sent")
            to, cc, bcc = (_recipients(raw, k) for k in ("toRecipients", "ccRecipients", "bccRecipients"))
            if not (to or cc or bcc):
                raise Failure("conflict", "the draft has no recipient: nothing was sent")
            content = raw.get("body")
            text = content.get("content") if isinstance(content, dict) else None
            if has_iban(_str(raw, "subject")) or has_iban(text if isinstance(text, str) else None):
                raise invalid(
                    "the draft carries a bank account number (an IBAN): this server never sends a bank detail; "
                    "a person sends it from Outlook"
                )
            await self.graph.send("POST", token, f"{path}/send", headers=IMMUTABLE_IDS)
            return Sent(
                as_of=self._now(),
                draft_id=identifier,
                subject=_str(raw, "subject"),
                to=to,
                cc=cc,
                bcc_count=len(bcc),
                sent=True,
            )

        return await self._write("send_draft", action_key, {"draft_id": identifier}, perform)

    async def list_attachments(self, token: str, message_id: str, mailbox: str | None = None) -> Attachments:
        """A message's attachments: name, size, type, never their content."""
        owner = owner_of(mailbox, "mailbox")
        identifier = _graph_id(message_id, "message_id")
        body = await self.graph.get(
            token,
            f"{base_of(owner)}/messages/{_segment(identifier)}/attachments",
            {"$select": "id,name,size,contentType,isInline", "$top": str(MAX_ATTACHMENTS_LISTED + 1)},
            headers=IMMUTABLE_IDS,
        )
        found: list[AttachmentInfo] = []
        for raw in body.get("value") or []:
            if not isinstance(raw, dict) or not _str(raw, "id"):
                continue
            size = raw.get("size")
            found.append(
                AttachmentInfo(
                    id=str(raw["id"]),
                    name=_str(raw, "name"),
                    size=size if isinstance(size, int) else None,
                    content_type=_str(raw, "contentType"),
                    kind=_KINDS.get(str(raw.get("@odata.type")), "unknown"),
                    is_inline=raw.get("isInline") is True,
                )
            )
        return Attachments(
            as_of=self._now(),
            message_id=identifier,
            mailbox=owner,
            attachments=found[:MAX_ATTACHMENTS_LISTED],
            truncated=len(found) > MAX_ATTACHMENTS_LISTED,
        )

    async def save_attachment_to_site(
        self,
        token: str,
        message_id: str,
        attachment_id: str,
        site: str,
        folder: str | None = None,
        file_name: str | None = None,
        mailbox: str | None = None,
        action_key: str | None = None,
    ) -> SavedFile:
        """Copies a file attached to a message into a folder of a SharePoint site's document library, never
        over an existing file."""
        owner = owner_of(mailbox, "mailbox")
        message = _graph_id(message_id, "message_id")
        attachment = _graph_id(attachment_id, "attachment_id")
        where = _site(site)
        segments = _folder(folder)
        name = _file_name(file_name) if file_name is not None else None
        arguments = {
            "mailbox": owner,
            "message_id": message,
            "attachment_id": attachment,
            "site": where,
            "folder": segments,
            "file_name": name,
        }
        path = f"{base_of(owner)}/messages/{_segment(message)}/attachments/{_segment(attachment)}"

        async def perform(_: str) -> SavedFile:
            meta = await self.graph.get(token, path, {"$select": "id,name,size,contentType"}, headers=IMMUTABLE_IDS)
            kind = _KINDS.get(str(meta.get("@odata.type")), "unknown")
            if kind != "file":
                raise invalid(f"the attachment is not a file (a {kind} attachment): only a file is copied to a site")
            size = meta.get("size")
            if isinstance(size, int) and size > MAX_ATTACHMENT_BYTES:
                raise invalid(f"the attachment is larger than {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MiB")
            target = name or _file_name(_str(meta, "name") or "attachment", "the attachment's name")
            full = await self.graph.get(token, path, headers=IMMUTABLE_IDS)
            encoded = full.get("contentBytes")
            if not isinstance(encoded, str):
                raise Failure("upstream_error", "Microsoft Graph answered a file attachment without its content")
            try:
                content = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise Failure("upstream_error", "Microsoft Graph answered an attachment that is not base64") from None
            if len(content) > MAX_ATTACHMENT_BYTES:
                raise invalid(f"the attachment is larger than {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MiB")
            found = await self.graph.get(token, f"/sites/{where}", {"$select": "id,webUrl,displayName"})
            site_id = _str(found, "id")
            if not site_id:
                raise Failure("upstream_error", "Microsoft Graph answered a site without an id")
            drive_path = "/".join(_segment(s) for s in [*segments, target])
            try:
                item = await self.graph.send(
                    "PUT",
                    token,
                    f"/sites/{quote(site_id, safe=',')}/drive/root:/{drive_path}:/content",
                    content=content,
                    params={"@microsoft.graph.conflictBehavior": "fail"},
                    headers={"Content-Type": "application/octet-stream"},
                )
            except Failure as failure:
                if failure.code == "conflict":
                    raise Failure(
                        "conflict",
                        f"a file named {target!r} is already in that folder: nothing was overwritten; give another "
                        "`file_name`",
                        failure.status,
                    ) from None
                raise
            item_id = _str(item, "id")
            if not item_id:
                raise Failure("upstream_error", "Microsoft Graph answered a file without an id")
            size_written = item.get("size")
            return SavedFile(
                as_of=self._now(),
                item_id=item_id,
                name=_str(item, "name") or target,
                size=size_written if isinstance(size_written, int) else len(content),
                web_url=_str(item, "webUrl"),
                site_id=site_id,
                site_web_url=_str(found, "webUrl"),
                folder="/".join(segments),
                message_id=message,
                attachment_id=attachment,
            )

        return await self._write("save_attachment_to_site", action_key, arguments, perform)

    # ─────────────────────────── calendar ───────────────────────────

    async def create_event(
        self,
        token: str,
        subject: str,
        start: str,
        end: str,
        attendees: list[str] | None = None,
        location: str | None = None,
        body: str | None = None,
        body_type: str = "text",
        calendar_owner: str | None = None,
        action_key: str | None = None,
    ) -> EventWritten:
        owner = owner_of(calendar_owner, "calendar_owner")
        title = _line(subject, "subject", SUBJECT_MAX)
        low, high = parse_moment(start, "start"), parse_moment(end, "end")
        _span(low, high)
        people = _addresses(attendees, "attendees")
        if len(people) > MAX_RECIPIENTS:
            raise invalid(f"an event has at most {MAX_RECIPIENTS} attendees")
        place = _line(location, "location", LOCATION_MAX, required=False)
        content, kind = _body(body, body_type)
        refuse_bank_details(title, place, content)
        base = base_of(owner)
        arguments = {
            "subject": title,
            "start": iso(low),
            "end": iso(high),
            "attendees": people,
            "location": place,
            "body": content,
            "body_type": kind,
            "calendar_owner": owner,
        }
        select = "id,webLink,subject,start,end,attendees"

        async def perform(action_key: str) -> EventWritten:
            marked = mark(action_key)
            existing = await self._marked(token, f"{base}/events", marked, select)
            if existing is not None:
                return self._event(existing, owner, created=False)
            event: dict[str, Any] = {
                "subject": title,
                "start": _graph_slot(low),
                "end": _graph_slot(high),
                "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in people],
                "singleValueExtendedProperties": [{"id": ACTION_PROPERTY, "value": marked}],
            }
            if place:
                event["location"] = {"displayName": place}
            if content:
                event["body"] = {"contentType": kind, "content": content}
            created = await self.graph.send(
                "POST", token, f"{base}/events", json=event, headers={**IMMUTABLE_IDS, **UTC_PREFERENCE}
            )
            return self._event(created, owner, created=True)

        return await self._write("create_event", action_key, arguments, perform)

    def _event(self, raw: dict[str, Any], owner: str, *, created: bool) -> EventWritten:
        event_id = _str(raw, "id")
        if not event_id:
            raise Failure("upstream_error", "Microsoft Graph answered an event without an id")
        start, end = graph_moment(raw.get("start")), graph_moment(raw.get("end"))
        return EventWritten(
            as_of=self._now(),
            event_id=event_id,
            web_link=_str(raw, "webLink"),
            calendar_owner=owner,
            subject=_str(raw, "subject"),
            start=iso(start) if start else None,
            end=iso(end) if end else None,
            attendees=_recipients(raw, "attendees"),
            created=created,
        )

    async def update_event(
        self,
        token: str,
        event_id: str,
        changes: dict[str, Any] | str,
        calendar_owner: str | None = None,
        action_key: str | None = None,
    ) -> EventUpdated:
        """Changes an event's subject, times, location, body or attendees, and answers the values it replaced
        (`previous`), which an `update_event` with them as `changes` writes back."""
        owner = owner_of(calendar_owner, "calendar_owner")
        identifier = _graph_id(event_id, "event_id")
        if isinstance(changes, str):
            try:
                changes = json.loads(changes)
            except ValueError:
                raise invalid("`changes` is an object (or its JSON)") from None
        if not isinstance(changes, dict) or not changes:
            raise invalid("`changes` is a non-empty object")
        unknown = sorted(set(changes) - EVENT_CHANGES)
        if unknown:
            raise invalid(f"`changes` takes {', '.join(sorted(EVENT_CHANGES))}; not {', '.join(unknown)}")
        if "body_type" in changes and "body" not in changes:
            raise invalid("`body_type` goes with `body`")
        clean: dict[str, Any] = {}
        patch: dict[str, Any] = {}
        if "subject" in changes:
            clean["subject"] = _line(changes["subject"], "subject", SUBJECT_MAX)
            patch["subject"] = clean["subject"]
        if "location" in changes:
            clean["location"] = _line(changes["location"], "location", LOCATION_MAX, required=False)
            patch["location"] = {"displayName": clean["location"]}
        if "body" in changes:
            clean["body"], clean["body_type"] = _body(changes["body"], changes.get("body_type", "text"))
            patch["body"] = {"contentType": clean["body_type"], "content": clean["body"]}
        if "attendees" in changes:
            clean["attendees"] = _addresses(changes["attendees"] or [], "attendees")
            if len(clean["attendees"]) > MAX_RECIPIENTS:
                raise invalid(f"an event has at most {MAX_RECIPIENTS} attendees")
            patch["attendees"] = [{"emailAddress": {"address": a}, "type": "required"} for a in clean["attendees"]]
        moments = {k: parse_moment(str(changes[k]), k) for k in ("start", "end") if k in changes}
        for key, moment in moments.items():
            clean[key] = iso(moment)
            patch[key] = _graph_slot(moment)
        refuse_bank_details(clean.get("subject"), clean.get("location"), clean.get("body"))
        path = f"{base_of(owner)}/events/{_segment(identifier)}"
        arguments = {"event_id": identifier, "calendar_owner": owner, "changes": clean}

        async def perform(_: str) -> EventUpdated:
            raw = await self.graph.get(
                token,
                path,
                {"$select": "id,webLink,subject,start,end,location,body,attendees,isCancelled"},
                headers={**IMMUTABLE_IDS, **UTC_PREFERENCE},
            )
            if raw.get("isCancelled") is True:
                raise Failure("conflict", "the event is cancelled: it is not changed")
            current_start, current_end = graph_moment(raw.get("start")), graph_moment(raw.get("end"))
            low, high = moments.get("start", current_start), moments.get("end", current_end)
            if low is not None and high is not None:
                _span(low, high)
            previous: dict[str, Any] = {}
            if "subject" in clean:
                previous["subject"] = _str(raw, "subject") or ""
            if "location" in clean:
                place = raw.get("location")
                previous["location"] = (place.get("displayName") if isinstance(place, dict) else None) or ""
            if "body" in clean:
                given = raw.get("body")
                old: dict[str, Any] = given if isinstance(given, dict) else {}
                old_type = "html" if str(old.get("contentType", "text")).lower() == "html" else "text"
                content = old.get("content")
                old_content = content if isinstance(content, str) else ""
                old_content = sanitise_html(old_content) if old_type == "html" else old_content.strip()
                if len(old_content) > BODY_MAX:
                    raise Failure(
                        "conflict",
                        f"the event's body is longer than {BODY_MAX} characters: it could not be written back, so it "
                        "is not changed",
                    )
                previous["body"], previous["body_type"] = old_content, old_type
            if "attendees" in clean:
                previous["attendees"] = _recipients(raw, "attendees")
            if "start" in clean:
                previous["start"] = iso(current_start) if current_start else None
            if "end" in clean:
                previous["end"] = iso(current_end) if current_end else None
            updated = await self.graph.send(
                "PATCH", token, path, json=patch, headers={**IMMUTABLE_IDS, **UTC_PREFERENCE}
            )
            start, end = graph_moment(updated.get("start")), graph_moment(updated.get("end"))
            return EventUpdated(
                as_of=self._now(),
                event_id=identifier,
                web_link=_str(updated, "webLink") or _str(raw, "webLink"),
                calendar_owner=owner,
                changed=sorted(k for k in clean if k != "body_type"),
                previous=previous,
                subject=_str(updated, "subject"),
                start=iso(start) if start else None,
                end=iso(end) if end else None,
            )

        return await self._write("update_event", action_key, arguments, perform)

    async def delete_event(
        self, token: str, event_id: str, calendar_owner: str | None = None, action_key: str | None = None
    ) -> EventDeleted:
        """Deletes an event this server created (it carries an action's mark): `create_event`'s compensation.
        An event the person or anyone else made is refused."""
        owner = owner_of(calendar_owner, "calendar_owner")
        identifier = _graph_id(event_id, "event_id")
        path = f"{base_of(owner)}/events/{_segment(identifier)}"

        async def perform(_: str) -> EventDeleted:
            raw = await self.graph.get(
                token,
                path,
                {
                    "$select": "id,subject",
                    "$expand": f"singleValueExtendedProperties($filter=id eq '{ACTION_PROPERTY}')",
                },
                headers=IMMUTABLE_IDS,
            )
            marks = [
                p
                for p in raw.get("singleValueExtendedProperties") or []
                if isinstance(p, dict) and p.get("id") == ACTION_PROPERTY and p.get("value")
            ]
            if not marks:
                raise Failure(
                    "forbidden", "this event was not created by this server: delete_event deletes only its own events"
                )
            await self.graph.send("DELETE", token, path, headers=IMMUTABLE_IDS)
            return EventDeleted(
                as_of=self._now(),
                event_id=identifier,
                calendar_owner=owner,
                subject=_str(raw, "subject"),
                deleted=True,
            )

        return await self._write("delete_event", action_key, {"event_id": identifier, "calendar_owner": owner}, perform)
