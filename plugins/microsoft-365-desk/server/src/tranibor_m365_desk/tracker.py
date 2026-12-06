# SPDX-License-Identifier: Apache-2.0
"""The tracker profile over two intake channels, and the reply to the requester (`TRACKER_PROFILE.md`).

- **The shared mailbox**: each message of its Inbox not yet categorised `Tranibor: …` is a candidate;
  the item's state is its `Tranibor: <state>` category, the platform's status note is kept in a
  single-value extended property of the message (never seen by the requester), and closing sets
  `Tranibor: Done`.
- **A Teams channel**: each message that mentions the bot is an event (`tracker_parse_event`, its JWT
  verified); Teams keeps no state of ours, so the state writes are successful no-ops.

`reply` answers the REQUESTER in the original thread (a mail reply, or a reply in the Teams thread),
idempotent through the platform's `action_key`; it is a governed action's effect, so a workflow decides
its text. `tracker_comment` writes NOTHING to Microsoft 365: the platform comments for its own readers
(a question to a person with a console link, a command's answer), and none of that is the requester's
to read. A key that is not this server's (a fan-out child's `mail:<id>.<n>`, another tracker's) is a
successful no-op for every write the platform mirrors (state, status, close, comment), and a refusal for
a read and for `reply`.

A finance mailbox (`finance.py`) adds the classification of a message into a configured category
(`set_category`), the forward of a message to an allowed address under a person's approval (`forward`), and
the filing of an attachment into a document library (`list_attachments`, `file_attachment`). IBAN-shaped
text never leaves the server, and a message that asks to change bank details is flagged
(`fields.fraud_signals`) and never processed: `reply`, `forward` and `file_attachment` refuse it.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

import structlog

from .botauth import BotAuth
from .config import FOLDER, Channel, Settings, allowed_service_url
from .errors import Failure, Refused
from .finance import BANK_DETAILS_CHANGE, file_name, fraud_signals, has_bank_details, mask
from .keys import MAX_KEY, MailKey, TeamsKey, is_self_or_child, mail_key, parse_key, teams_key
from .microsoft import Connector, Graph, segment
from .text import BODY_MAX, REPLY_MAX, TITLE_MAX, as_teams_markup, body_text, clip, html_to_text, strip_mentions

CREATED = "tracker.item.created"
#: The category prefix that says Tranibor holds a message: `Tranibor: In progress`, `Tranibor: Done`.
CATEGORY_PREFIX = "Tranibor:"
#: The former prefix (the core's ADR 0226): a message a server before 0.1.3 categorised `Choregos: …` is
#: still taken, its state still read; a state change replaces that category by the new one, so a message
#: never carries two states.
# former name, read until 0.32.0 (ADR 0226); what an earlier version wrote stays found
FORMER_CATEGORY_PREFIX = "Choregos:"
CATEGORY_PREFIXES = (CATEGORY_PREFIX, FORMER_CATEGORY_PREFIX)
DONE = "Done"
#: The state of a message no one took yet.
NEW = "New"
#: The property set (a GUID of this plugin's own) of the single-value extended properties it writes.
PROPERTY_SET = "{793633a1-729c-497c-930e-276450befa92}"
#: The names the plugin gives its extended properties, then the former ones (the core's ADR 0226), still
#: read: a reply a server before 0.1.3 sent carries `choregos-action`, a status it kept `choregos-status-…`.
# former name, read until 0.32.0 (ADR 0226); what an earlier version wrote stays found
PROPERTY_NAME, FORMER_PROPERTY_NAME = "tranibor", "choregos"
ACTION_PROPERTY = f"String {PROPERTY_SET} Name {PROPERTY_NAME}-action"
ACTION_PROPERTIES = (ACTION_PROPERTY, f"String {PROPERTY_SET} Name {FORMER_PROPERTY_NAME}-action")
IMMUTABLE_IDS = {"Prefer": 'IdType="ImmutableId"'}
MESSAGE_FIELDS = (
    "id,subject,body,from,sender,webLink,categories,receivedDateTime,lastModifiedDateTime,conversationId,hasAttachments"
)
#: PidTagMessageClass: an out-of-office reply (`IPM.Note.Rules.OofTemplate…`), a report (`REPORT.…`, NDRs).
MESSAGE_CLASS = "String 0x001A"
_AUTOMATIC_CLASSES = ("ipm.note.rules.ooftemplate", "report.")
#: How many of the mailbox's newest messages are read to know which conversations Tranibor already took.
TAKEN_SCAN = 200
PAGE_SIZE = 50
CANDIDATE_PAGES = 10
REPLY_PAGES = 4
MAX_LIST = 200
MAX_EVENT_BODY = 1 << 20
MAX_STATUS = 8000
#: The largest attachment `file_attachment` files (a simple upload; Graph accepts larger ones in sessions).
MAX_FILED_BYTES = 25 * 1024 * 1024
MAX_ATTACHMENTS = 50
FILE_ATTACHMENT = "#microsoft.graph.fileAttachment"
_ATTACHMENT_KINDS = {
    FILE_ATTACHMENT: "file",
    "#microsoft.graph.itemAttachment": "item",
    "#microsoft.graph.referenceAttachment": "reference",
}
#: An attachment id as Graph gives it (base64, longer than a message's).
_ATTACHMENT_ID = re.compile(r"^[A-Za-z0-9+/=_-]{1,400}$")
#: How many conversations' service URLs, and replies sent, one process remembers.
MEMORY = 1024
_MARKER = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
_UNSAFE_IN_CATEGORY = re.compile(r"[\x00-\x1f,;]+")

log = structlog.get_logger("tranibor_m365_desk.tracker")


def status_property(marker: str, name: str = PROPERTY_NAME) -> str:
    return f"String {PROPERTY_SET} Name {name}-status-{marker}"


def status_properties(marker: str) -> list[str]:
    """Where a status note handed `marker` may be: the property written first, then under the marker's
    twin (the core hands `choregos:status` until its ADR 0226 window closes, `tranibor:status` after), then
    the former property name for both."""
    twins = [marker]
    for prefix, other in (("choregos:", "tranibor:"), ("tranibor:", "choregos:")):
        if marker.startswith(prefix):
            twins.append(other + marker.removeprefix(prefix))
    return [status_property(m, name) for name in (PROPERTY_NAME, FORMER_PROPERTY_NAME) for m in twins]


def reference(action_key: str) -> str:
    """A short, stable reference of one governed reply: the same action, the same reference."""
    return "desk-" + hashlib.sha256(action_key.encode()).hexdigest()[:12]


def state_of(categories: Any) -> str | None:
    """`Tranibor: In progress` (or the former `Choregos: In progress`) → `In progress`; `None` when no
    category is Tranibor's."""
    for category in categories if isinstance(categories, list) else []:
        prefix = _prefix_of(category)
        if prefix is not None:
            return str(category)[len(prefix) :].strip() or None
    return None


def _prefix_of(category: Any) -> str | None:
    """The Tranibor prefix `category` starts with, under either name."""
    if not isinstance(category, str):
        return None
    return next((prefix for prefix in CATEGORY_PREFIXES if category.startswith(prefix)), None)


def _odata(value: str) -> str:
    return value.replace("'", "''")


def _bounded_put(memory: OrderedDict[str, str], key: str, value: str) -> None:
    memory[key] = value
    memory.move_to_end(key)
    while len(memory) > MEMORY:
        memory.popitem(last=False)


class Desk:
    def __init__(self, settings: Settings, graph: Graph, connector: Connector, bot: BotAuth) -> None:
        self.settings = settings
        self.graph = graph
        self.connector = connector
        self.bot = bot
        #: The service URL of the last verified activity of each channel: the one the Bot Connector asks
        #: replies to go to. Lost on a restart, when the configured `service_url` is used instead.
        self._service_urls: OrderedDict[str, str] = OrderedDict()
        #: Teams replies this process sent, by reference: a replay within the process sends nothing.
        self._sent: OrderedDict[str, str] = OrderedDict()

    # ─────────────────────────── helpers ───────────────────────────

    def _mailbox(self) -> str:
        if self.settings.mailbox is None:
            raise Refused("no shared mailbox is configured (M365_DESK_MAILBOX)")
        return f"/users/{segment(self.settings.mailbox)}"

    def _channel(self, key: TeamsKey) -> Channel:
        channel = self.settings.channel(key.channel_id)
        if channel is None:
            raise Refused(f"the channel of {key.key} is not one this desk answers (M365_DESK_TEAMS)")
        return channel

    def _message_path(self, channel: Channel, key: TeamsKey) -> str:
        root = _thread(channel, key)
        return root if key.is_root else f"{root}/replies/{segment(key.activity_id)}"

    def _ours(self, key: str) -> MailKey | TeamsKey | None:
        """The key when it is this desk's AND its channel is configured: what a mirrored write acts on."""
        parsed = parse_key(key)
        if isinstance(parsed, MailKey) and self.settings.mailbox is None:
            return None
        if isinstance(parsed, TeamsKey) and self.settings.channel(parsed.channel_id) is None:
            return None
        return parsed

    async def _mail(self, key: MailKey, select: str, expand: str | None = None) -> dict[str, Any]:
        found = await self._mail_if_there(key, select, expand)
        if found is None:
            raise Refused(f"no message {key.key} in the shared mailbox")
        return found

    async def _is_automatic(self, key: MailKey) -> bool:
        """An out-of-office reply, a delivery report, an `Auto-Submitted` message: read on the message itself,
        with the `$select` and `$expand` Graph documents for one message (one call per candidate)."""
        found = await self._mail_if_there(
            key, "id,internetMessageHeaders", f"singleValueExtendedProperties($filter=id eq '{MESSAGE_CLASS}')"
        )
        return found is not None and _automatic(found)

    async def _mail_if_there(self, key: MailKey, select: str, expand: str | None = None) -> dict[str, Any] | None:
        """The message, or `None` when Graph finds none (deleted, or out of the mailbox)."""
        params = {"$select": select, **({"$expand": expand} if expand else {})}
        try:
            return await self.graph.request(
                "GET", f"{self._mailbox()}/messages/{segment(key.message_id)}", params=params, headers=IMMUTABLE_IDS
            )
        except Failure as failure:
            if failure.code == "not_found":
                return None
            raise

    async def _patch_mail(self, key: MailKey, values: dict[str, Any]) -> bool:
        """`False` when the message is gone: a mirrored write on it is a no-op, not a failure."""
        try:
            await self.graph.request(
                "PATCH", f"{self._mailbox()}/messages/{segment(key.message_id)}", json=values, headers=IMMUTABLE_IDS
            )
        except Failure as failure:
            if failure.code == "not_found":
                return False
            raise
        return True

    # ─────────────────────────── reads ───────────────────────────

    async def fetch_item(self, key: str) -> dict[str, Any]:
        parsed = parse_key(key)
        if parsed is None:
            raise Refused(
                f"{key!r} is not a work item of this desk (mail:<message id> or teams:<conversation>;<activity>)"
            )
        if isinstance(parsed, MailKey):
            return await self._fetch_mail(parsed)
        return await self._fetch_teams(parsed)

    async def _fetch_mail(self, key: MailKey) -> dict[str, Any]:
        message = await self._mail(key, MESSAGE_FIELDS)
        categories = [c for c in message.get("categories") or [] if isinstance(c, str)]
        state = state_of(categories)
        body = _dict(message.get("body"))
        sender = message.get("from") or message.get("sender") or {}
        address = (sender.get("emailAddress") or {}).get("address") if isinstance(sender, dict) else None
        has_attachments = bool(message.get("hasAttachments"))
        subject = str(message.get("subject") or "(no subject)")
        text = body_text(str(body.get("content") or ""), body.get("contentType"))
        return {
            "key": key.key,
            "title": clip(mask(subject), TITLE_MAX),
            "body": clip(mask(text), BODY_MAX),
            "url": message.get("webLink"),
            "state": state or NEW,
            "labels": [] if state else [self.settings.start_label],
            "item_type": "mail",
            "assignees": [],
            "author": str(address) if address else None,
            "created_at": message.get("receivedDateTime"),
            "updated_at": message.get("lastModifiedDateTime"),
            "closed_at": None,
            "fields": {
                "channel": "mail",
                "mailbox": self.settings.mailbox,
                "conversation_id": message.get("conversationId"),
                # Attachments are never read here: said, so a person knows to look (`list_attachments`).
                "has_attachments": has_attachments,
                # The configured category the message is in, if any (`set_category`).
                "category": self._category_of(categories),
                # `bank_details_change`: a request to change bank details, flagged and never processed.
                "fraud_signals": fraud_signals(subject, text),
            },
            "comments": [],
        }

    async def _fetch_teams(self, key: TeamsKey) -> dict[str, Any]:
        channel = self._channel(key)
        try:
            message = await self.graph.request("GET", self._message_path(channel, key))
        except Failure as failure:
            if failure.code == "not_found":
                raise Refused(f"no message {key.key} in the channel") from None
            raise
        body = _dict(message.get("body"))
        bot_mentions = {
            str(m.get("id"))
            for m in message.get("mentions") or []
            if isinstance(m, dict)
            and ((m.get("mentioned") or {}).get("application") or {}).get("id") == self.settings.bot_id
        }
        content = strip_mentions(str(body.get("content") or ""), bot_mentions)
        whole = body_text(content, body.get("contentType"))
        text = clip(mask(whole), BODY_MAX)
        subject = str(message.get("subject") or "").strip()
        signals = fraud_signals(subject, whole)
        subject = mask(subject)
        first_line = next((line for line in text.split("\n") if line.strip()), "")
        sender = message.get("from") or {}
        who = (sender.get("user") or sender.get("application") or {}) if isinstance(sender, dict) else {}
        author = who.get("userPrincipalName") or who.get("displayName") or who.get("id")
        return {
            "key": key.key,
            "title": clip(subject or first_line or "(no text)", TITLE_MAX),
            "body": text,
            "url": message.get("webUrl"),
            # Teams keeps no state of Tranibor's: a Teams item is always new, and labelled to start.
            "state": NEW,
            "labels": [self.settings.start_label],
            "item_type": "teams",
            "assignees": [],
            "author": str(author) if author else None,
            "created_at": message.get("createdDateTime"),
            "updated_at": message.get("lastModifiedDateTime"),
            "closed_at": None,
            "fields": {
                "channel": "teams",
                "team_id": channel.team_id,
                "channel_id": channel.channel_id,
                "conversation_id": key.conversation_id,
                "activity_id": key.activity_id,
                "root_id": key.root_id,
                "has_attachments": bool(message.get("attachments")),
                "fraud_signals": signals,
            },
            "comments": [],
        }

    async def list_candidates(self, limit: int = 50) -> dict[str, Any]:
        """Inbox messages no one took, newest first. Teams items come as events only.

        Not a candidate: a message categorised `Tranibor: …` or `Choregos: …` (the platform took it); an
        automatic one (an `Auto-Submitted` header other than `no`, an out-of-office reply, a delivery
        report); a follow-up in a conversation where a message is so categorised among the mailbox's
        `TAKEN_SCAN` newest (the requester's "thanks" is not a new request)."""
        if self.settings.mailbox is None:
            return {"keys": [], "reason": "no shared mailbox configured: Teams messages arrive as events only"}
        wanted = max(1, min(limit, MAX_LIST))
        keys: list[str] = []
        skipped = 0
        taken = await self._taken_conversations()
        ignored = 0
        # Only what Graph documents on a LIST: the headers and the message class are read message by
        # message below, the way Graph documents them (a single message's `$select`/`$expand`).
        params = {
            "$select": "id,categories,receivedDateTime,conversationId",
            "$orderby": "receivedDateTime desc",
            "$top": str(PAGE_SIZE),
        }
        pages = self.graph.pages(
            f"{self._mailbox()}/mailFolders/inbox/messages", params, max_pages=CANDIDATE_PAGES, headers=IMMUTABLE_IDS
        )
        async for page in pages:
            for message in page:
                if state_of(message.get("categories")) is not None:
                    continue
                if str(message.get("conversationId") or "") in taken:
                    ignored += 1
                    continue
                key = mail_key(str(message.get("id") or ""))
                if key is None:
                    skipped += 1
                    continue
                if await self._is_automatic(key):
                    ignored += 1
                    continue
                keys.append(key.key)
                if len(keys) >= wanted:
                    break
            if len(keys) >= wanted:
                break
        result: dict[str, Any] = {"keys": keys}
        if ignored:
            log.info("candidates_ignored", ignored=ignored, reason="automatic, or a follow-up of a taken thread")
        if skipped:
            log.warning("candidates_skipped", skipped=skipped, reason="message id too long for a key")
            result["reason"] = (
                f"{skipped} message(s) skipped: their id makes a key (or its fan-out children's) longer than "
                f"{MAX_KEY} characters"
            )
            result["skipped"] = skipped
        return result

    async def _taken_conversations(self) -> set[str]:
        """The conversations of the mailbox's newest messages (every folder) that Tranibor took."""
        found = await self.graph.request(
            "GET",
            f"{self._mailbox()}/messages",
            params={
                "$select": "conversationId,categories",
                "$orderby": "receivedDateTime desc",
                "$top": str(TAKEN_SCAN),
            },
            headers=IMMUTABLE_IDS,
        )
        return {
            str(m.get("conversationId"))
            for m in found.get("value") or []
            if isinstance(m, dict) and m.get("conversationId") and state_of(m.get("categories")) is not None
        }

    async def parse_event(self, headers: Mapping[str, str], body: str) -> dict[str, Any]:
        """A Bot Connector delivery: verified (its JWT), then a mention of the bot in a configured channel
        becomes `tracker.item.created`. A verified activity of another kind gives no event."""
        unverified: dict[str, Any] = {"verified": False, "events": []}
        if not self.settings.teams or len(body.encode()) > MAX_EVENT_BODY:
            return unverified
        try:
            activity = json.loads(body)
        except ValueError:
            return unverified
        if not isinstance(activity, dict):
            return unverified
        authorization = next((v for k, v in headers.items() if k.lower() == "authorization"), None)
        if await self.bot.verify(authorization, activity) is None:
            return unverified
        event = self._event(activity)
        return {"verified": True, "events": [event] if event else []}

    def _event(self, activity: dict[str, Any]) -> dict[str, str] | None:
        def ignored(reason: str) -> dict[str, str] | None:
            log.info("activity_ignored", reason=reason, type=str(activity.get("type"))[:40])
            return None

        if activity.get("type") != "message":
            return ignored("not a message")
        if activity.get("channelId") != "msteams":
            return ignored("not Teams")
        data = _dict(activity.get("channelData"))
        channel_id = str(_dict(data.get("channel")).get("id") or "")
        tenant_id = str(_dict(data.get("tenant")).get("id") or "")
        # `team.id` is the team's thread id (`19:…@thread.tacv2`), not its group id: the configured channel
        # (checked against the conversation below) and the tenant decide. The group id comes, sometimes, as
        # `team.aadGroupId`: when it does, it must be the configured team's.
        group_id = _dict(data.get("team")).get("aadGroupId")
        channel = self.settings.channel(channel_id)
        if channel is None:
            return ignored("not a configured channel")
        if group_id is not None and str(group_id).lower() != channel.team_id.lower():
            return ignored("another team's group id")
        if tenant_id.lower() != self.settings.tenant_id.lower():
            return ignored("another tenant")
        conversation = _dict(activity.get("conversation"))
        key = teams_key(str(conversation.get("id") or ""), str(activity.get("id") or ""))
        if key is None or key.channel_id != channel_id:
            return ignored("not a channel message of that channel")
        # With the channel's RSC every message of the channel is delivered: a request is one that mentions
        # THIS bot (an entity of type mention naming `28:<bot app id>`).
        bot = f"28:{self.settings.bot_id}"
        mentions = [
            _dict(entity)
            for entity in activity.get("entities") or []
            if _dict(entity).get("type") == "mention"
            and str(_dict(_dict(entity).get("mentioned")).get("id") or "") == bot
        ]
        if not mentions:
            return ignored("no mention of the bot")
        text = str(activity.get("text") or "")
        for mention in mentions:
            text = text.replace(str(mention.get("text") or ""), "")
        if not html_to_text(text):
            return ignored("a mention of the bot and nothing else")
        service_url = str(activity.get("serviceUrl") or "")
        if allowed_service_url(service_url):
            _bounded_put(self._service_urls, channel_id, service_url)
        return {"kind": CREATED, "item_key": key.key, "delivery_id": str(activity["id"])}

    # ─────────────────────────── writes ───────────────────────────

    async def create_item(self) -> dict[str, Any]:
        raise Refused("this desk does not create work items: they come from the shared mailbox and the Teams channels")

    async def set_state(
        self, key: str, status: str | None, label: str | None, remove_labels: list[str] | None
    ) -> dict[str, Any]:
        """The category `Tranibor: <status>`; without a status, the one the label names. The core's
        `mirror_state` always sends a label (`tranibor:<state>` when the workflow maps none, `choregos:<state>`
        from a core before 0.30.0) and a status only when the workflow maps one, so every message the platform
        took is categorised, and only those. The former category `Choregos: …` is replaced, never kept beside.
        """
        ignored = (["label"] if label and status else []) + (["remove_labels"] if remove_labels else [])
        unchanged = {"key": _echo(key), "changed": False, "state": None, "ignored": ignored}
        named = status or _state_of_label(label)
        wanted = _UNSAFE_IN_CATEGORY.sub(" ", named or "").strip()[:60]
        parsed = self._ours(key)
        if not isinstance(parsed, MailKey) or not wanted:
            return unchanged
        message = await self._mail_if_there(parsed, "id,categories")
        if message is None:
            return unchanged
        categories = [c for c in message.get("categories") or [] if isinstance(c, str)]
        current = state_of(categories)
        if wanted == current and f"{CATEGORY_PREFIX} {wanted}" in categories:
            return {**unchanged, "state": current}
        kept = [c for c in categories if _prefix_of(c) is None]
        if not await self._patch_mail(parsed, {"categories": [*kept, f"{CATEGORY_PREFIX} {wanted}"]}):
            return unchanged
        return {**unchanged, "changed": True, "state": wanted}

    async def upsert_status(self, key: str, markdown: str, marker: str) -> dict[str, Any]:
        """The platform's status note, kept in an extended property of the message (one per marker): the
        requester never sees it. Written only when the text changed."""
        unwritten = {"key": _echo(key), "written": False}
        parsed = self._ours(key)
        if not isinstance(parsed, MailKey) or not markdown.strip():
            return unwritten
        if not _MARKER.match(marker):
            raise Refused("a marker is 1-80 letters, digits and . _ : -")
        places = status_properties(marker)
        current: Any = None
        for prop in places:  # the new name first: once written there, one read finds it
            message = await self._mail_if_there(
                parsed, "id", f"singleValueExtendedProperties($filter=id eq '{_odata(prop)}')"
            )
            if message is None:
                return unwritten
            current = next(
                (p.get("value") for p in message.get("singleValueExtendedProperties") or [] if isinstance(p, dict)),
                None,
            )
            if current is not None:
                break
        text = clip(markdown, MAX_STATUS)
        if current == text:
            return unwritten
        written = await self._patch_mail(parsed, {"singleValueExtendedProperties": [{"id": places[0], "value": text}]})
        return {**unwritten, "written": written}

    async def close(self, key: str) -> dict[str, Any]:
        unclosed = {"key": _echo(key), "closed": False, "state": None}
        parsed = self._ours(key)
        if not isinstance(parsed, MailKey):
            return unclosed
        message = await self._mail_if_there(parsed, "id,categories")
        if message is None:
            return unclosed
        categories = [c for c in message.get("categories") or [] if isinstance(c, str)]
        if state_of(categories) == DONE:  # under either prefix: a closed message is left as it is
            return {**unclosed, "state": DONE}
        kept = [c for c in categories if _prefix_of(c) is None]
        if not await self._patch_mail(parsed, {"categories": [*kept, f"{CATEGORY_PREFIX} {DONE}"]}):
            return unclosed
        return {**unclosed, "closed": True, "state": DONE}

    async def comment(self, key: str, markdown: str, action_key: str | None) -> dict[str, Any]:
        """The profile's comment, which the platform writes for its own readers (a person's question with
        a console link, a command's answer): never sent to the requester, so a successful no-op whatever
        the key. Only `reply`, a governed action's effect, speaks to the requester."""
        action = action_key or _text_action(key, markdown)
        return {"key": _echo(key), "id": f"comment:{reference(action)}", "written": False}

    async def reply(self, key: str, text: str, action_key: str | None, work_item_key: str | None) -> dict[str, Any]:
        """Answers the requester in the original thread, once per `action_key`, for the action's own work
        item only: `work_item_key` (the platform's) is `key` or a fan-out descendant of it (`key.1`,
        `key.1.3`); absent or another, the reply is refused."""
        if not text.strip():
            raise Refused("a reply needs a text")
        if len(text) > REPLY_MAX:
            raise Refused(f"a reply is at most {REPLY_MAX} characters ({len(text)} given)")
        parsed = parse_key(key)
        if parsed is None:
            raise Refused(f"{key!r} is not a work item of this desk: no thread to reply in")
        if not work_item_key:
            raise Refused("a reply needs the action's work item (work_item_key, the platform's): none was given")
        if not is_self_or_child(key, work_item_key):
            raise Refused("a reply goes to the thread of the action's own work item (or its fan-out parent's) only")
        if has_bank_details(text):
            raise Refused("a reply never carries bank details (an IBAN-shaped text)")
        await self._refuse_flagged(key, "replied to")
        action = action_key or _text_action(key, text)
        if isinstance(parsed, MailKey):
            return await self._reply_mail(parsed, text, action)
        return await self._reply_teams(parsed, text, action)

    async def _first(self, path: str, odata_filter: str) -> dict[str, Any] | None:
        found = await self.graph.request(
            "GET", path, params={"$filter": odata_filter, "$select": "id", "$top": "1"}, headers=IMMUTABLE_IDS
        )
        value = found.get("value")
        return value[0] if isinstance(value, list) and value and isinstance(value[0], dict) else None

    async def _first_of(self, path: str, filters: list[str]) -> dict[str, Any] | None:
        """The first message `path` holds under the first of `filters` that finds one."""
        for odata_filter in filters:
            found = await self._first(path, odata_filter)
            if found is not None:
                return found
        return None

    async def _reply_mail(self, key: MailKey, text: str, action: str) -> dict[str, Any]:
        """createReply (the draft born with its recipient, its body and the action's mark, in one call) →
        send. A sent message carrying the action is the reply already made; a draft carrying it (an attempt
        cut short) is sent instead of a new one. The reply goes to the original's sender (`from`) and to
        no one else: not its Reply-To, no Cc, no Bcc."""
        mailbox = self._mailbox()
        # Under the property's name, or its former one: a reply a server before 0.1.3 sent is the reply made.
        carries_action = [
            f"singleValueExtendedProperties/Any(ep: ep/id eq '{prop}' and ep/value eq '{_odata(action)}')"
            for prop in ACTION_PROPERTIES
        ]
        stable_id = f"reply:{reference(action)}"
        sent = await self._first_of(f"{mailbox}/mailFolders/sentitems/messages", carries_action)
        if sent is not None:
            log.info("reply_already_sent", work_item=key.key, channel="mail")
            return {"key": key.key, "channel": "mail", "id": stable_id, "message_id": sent.get("id"), "sent": False}
        draft = await self._first_of(f"{mailbox}/mailFolders/drafts/messages", carries_action)
        if draft is None:
            original = await self._mail_if_there(key, "id,from")
            if original is None:
                raise Refused(f"no message {key.key} in the shared mailbox: no thread to reply in")
            sender = _dict(_dict(original.get("from")).get("emailAddress")).get("address")
            if not isinstance(sender, str) or "@" not in sender:
                raise Refused(f"the message {key.key} has no sender address to reply to")
            message = {
                "toRecipients": [{"emailAddress": {"address": sender}}],
                "ccRecipients": [],
                "bccRecipients": [],
                "replyTo": [],
                "body": {"contentType": "text", "content": text},
                "singleValueExtendedProperties": [{"id": ACTION_PROPERTY, "value": action}],
            }
            create = f"{mailbox}/messages/{segment(key.message_id)}/createReply"
            try:
                draft = await self.graph.request("POST", create, json={"message": message}, headers=IMMUTABLE_IDS)
            except Failure as failure:
                if failure.status != 400:
                    raise
                # Graph documents createReply's `message` for its body only: a tenant refusing the rest gets
                # the documented sequence — a bare draft, then an update of its writable properties. A cut
                # between the two leaves an unmarked draft, never sent: the next attempt makes another.
                log.info("reply_create_fallback", work_item=key.key)
                draft = await self.graph.request("POST", create, headers=IMMUTABLE_IDS)
                await self.graph.request(
                    "PATCH", f"{mailbox}/messages/{segment(str(draft['id']))}", json=message, headers=IMMUTABLE_IDS
                )
        await self.graph.request("POST", f"{mailbox}/messages/{segment(str(draft['id']))}/send", headers=IMMUTABLE_IDS)
        log.info("reply_sent", work_item=key.key, channel="mail")
        return {"key": key.key, "channel": "mail", "id": stable_id, "message_id": draft.get("id"), "sent": True}

    async def _reply_teams(self, key: TeamsKey, text: str, action: str) -> dict[str, Any]:
        """A reply in the thread through the Bot Connector, carrying a visible reference of the action
        (`Ref: desk-…`): a reply of the bot carrying it in the thread (read with Graph) is the reply
        already made."""
        channel = self._channel(key)
        ref = reference(action)
        stable_id = f"reply:{ref}"
        answer = {"key": key.key, "channel": "teams", "id": stable_id}
        if ref in self._sent or await self._bot_reply_carrying(channel, key, ref):
            log.info("reply_already_sent", work_item=key.key, channel="teams")
            return {**answer, "sent": False}
        service_url = self._service_urls.get(key.channel_id, self.settings.service_url)
        activity = {
            "type": "message",
            # Derived from the action: a connector that keeps activity ids answers a replay with 409.
            "id": ref,
            "replyToId": key.activity_id,
            "textFormat": "xml",
            "text": f"{as_teams_markup(text)}<br><br>Ref: {ref}",
            "from": {"id": f"28:{self.settings.bot_id}"},
            "conversation": {"id": key.conversation_id},
        }
        status, _ = await self.connector.reply(service_url, key.conversation_id, key.activity_id, activity)
        _bounded_put(self._sent, ref, key.key)
        if status == 409:
            log.info("reply_already_sent", work_item=key.key, channel="teams", reason="conflict")
            return {**answer, "sent": False}
        log.info("reply_sent", work_item=key.key, channel="teams")
        return {**answer, "sent": True}

    async def _bot_reply_carrying(self, channel: Channel, key: TeamsKey, ref: str) -> bool:
        root = _thread(channel, key)
        async for page in self.graph.pages(f"{root}/replies", {"$top": str(PAGE_SIZE)}, max_pages=REPLY_PAGES):
            for message in page:
                sender = message.get("from") or {}
                application = (sender.get("application") or {}) if isinstance(sender, dict) else {}
                content = str((message.get("body") or {}).get("content") or "")
                if application.get("id") == self.settings.bot_id and f"Ref: {ref}" in content:
                    return True
        return False

    # ─────────────────────────── a finance mailbox ───────────────────────────

    def _category_of(self, categories: list[str]) -> str | None:
        configured = {c.lower(): c for c in self.settings.categories}
        return next((configured[c.lower()] for c in categories if c.lower() in configured), None)

    def _mail_only(self, key: str, what: str) -> MailKey:
        parsed = parse_key(key)
        if isinstance(parsed, TeamsKey):
            raise Refused(f"{what} works on a message of the shared mailbox, not on a Teams message")
        if not isinstance(parsed, MailKey):
            raise Refused(f"{key!r} is not a message of this desk (mail:<message id>)")
        self._mailbox()
        return parsed

    async def _refuse_flagged(self, key: str, what: str) -> None:
        """The fraud rule: a message asking to change bank details is never processed."""
        item = await self.fetch_item(key)
        if BANK_DETAILS_CHANGE in item["fields"].get("fraud_signals", []):
            log.warning("fraud_signal_refused", work_item=key[:MAX_KEY], action=what)
            raise Refused(
                f"the message {key[:MAX_KEY]} asks to change bank details: it is flagged as a fraud risk and is "
                f"never {what}; a person checks it with the sender, on a number already known"
            )

    async def list_attachments(self, key: str) -> dict[str, Any]:
        """The attachments of a mail message: their names, types and sizes, never their content."""
        parsed = self._mail_only(key, "list_attachments")
        try:
            found = await self.graph.request(
                "GET",
                f"{self._mailbox()}/messages/{segment(parsed.message_id)}/attachments",
                params={"$select": "id,name,contentType,size,isInline", "$top": str(MAX_ATTACHMENTS)},
                headers=IMMUTABLE_IDS,
            )
        except Failure as failure:
            if failure.code == "not_found":
                raise Refused(f"no message {parsed.key} in the shared mailbox") from None
            raise
        attachments = [
            {
                "id": str(a.get("id") or ""),
                "name": mask(str(a.get("name") or "")),
                "kind": _ATTACHMENT_KINDS.get(str(a.get("@odata.type") or ""), "other"),
                "content_type": str(a.get("contentType") or "") or None,
                "size": a.get("size") if isinstance(a.get("size"), int) else None,
                "is_inline": bool(a.get("isInline")),
            }
            for a in map(_dict, found.get("value") or [])
            if a.get("id")
        ]
        return {"key": parsed.key, "attachments": attachments}

    async def set_category(self, key: str, category: str) -> dict[str, Any]:
        """Puts the message in one configured category: another configured one is replaced; Tranibor's
        state and the categories a person gave are kept."""
        if not self.settings.categories:
            raise Refused("no category is configured for this mailbox (M365_DESK_CATEGORIES)")
        wanted = next((c for c in self.settings.categories if c.lower() == category.strip().lower()), None)
        if wanted is None:
            raise Refused(f"{category!r} is not a configured category: {', '.join(self.settings.categories)}")
        parsed = self._mail_only(key, "set_category")
        message = await self._mail(parsed, "id,categories")
        categories = [c for c in message.get("categories") or [] if isinstance(c, str)]
        configured = {c.lower() for c in self.settings.categories}
        kept = [c for c in categories if c.lower() not in configured]
        if self._category_of(categories) == wanted and len(kept) == len(categories) - 1:
            return {"key": parsed.key, "category": wanted, "changed": False}
        if not await self._patch_mail(parsed, {"categories": [*kept, wanted]}):
            raise Refused(f"no message {parsed.key} in the shared mailbox")
        log.info("category_set", work_item=parsed.key)
        return {"key": parsed.key, "category": wanted, "changed": True}

    async def forward(
        self, key: str, to: str, comment: str, action_key: str | None, work_item_key: str | None
    ) -> dict[str, Any]:
        """Forwards the message, its attachments with it, to one of the configured addresses, once per
        governed action, for the action's own work item only. A flagged message is never forwarded."""
        address = to.strip().lower()
        if not self.settings.forward_to:
            raise Refused("no forward address is configured for this mailbox (M365_DESK_FORWARD_TO)")
        if address not in self.settings.forward_to:
            raise Refused(f"{to!r} is not an address this mailbox forwards to: {', '.join(self.settings.forward_to)}")
        if len(comment) > REPLY_MAX:
            raise Refused(f"a forward's comment is at most {REPLY_MAX} characters ({len(comment)} given)")
        if has_bank_details(comment):
            raise Refused("a forward's comment never carries bank details (an IBAN-shaped text)")
        parsed = self._mail_only(key, "forward")
        if not work_item_key:
            raise Refused("a forward needs the action's work item (work_item_key, the platform's): none was given")
        if not is_self_or_child(key, work_item_key):
            raise Refused("a forward acts on the action's own work item (or its fan-out parent) only")
        await self._refuse_flagged(key, "forwarded")
        action = "forward:" + (action_key or _text_action(key, f"{address}\x1f{comment}"))
        mailbox = self._mailbox()
        carries_action = [
            f"singleValueExtendedProperties/Any(ep: ep/id eq '{ACTION_PROPERTY}' and ep/value eq '{_odata(action)}')"
        ]
        stable_id = f"forward:{reference(action)}"
        answer = {"key": parsed.key, "to": address, "id": stable_id}
        sent = await self._first_of(f"{mailbox}/mailFolders/sentitems/messages", carries_action)
        if sent is not None:
            log.info("forward_already_sent", work_item=parsed.key)
            return {**answer, "message_id": sent.get("id"), "sent": False}
        draft = await self._first_of(f"{mailbox}/mailFolders/drafts/messages", carries_action)
        if draft is None:
            recipients = [{"emailAddress": {"address": address}}]
            mark = [{"id": ACTION_PROPERTY, "value": action}]
            create = f"{mailbox}/messages/{segment(parsed.message_id)}/createForward"
            try:
                draft = await self.graph.request(
                    "POST",
                    create,
                    json={
                        "toRecipients": recipients,
                        "comment": comment,
                        "message": {"singleValueExtendedProperties": mark},
                    },
                    headers=IMMUTABLE_IDS,
                )
            except Failure as failure:
                if failure.code == "not_found":
                    raise Refused(f"no message {parsed.key} in the shared mailbox: nothing to forward") from None
                if failure.status != 400:
                    raise
                # As for a reply: the documented sequence, a draft then an update of its properties.
                log.info("forward_create_fallback", work_item=parsed.key)
                draft = await self.graph.request(
                    "POST", create, json={"toRecipients": recipients, "comment": comment}, headers=IMMUTABLE_IDS
                )
                await self.graph.request(
                    "PATCH",
                    f"{mailbox}/messages/{segment(str(draft['id']))}",
                    json={
                        "toRecipients": recipients,
                        "ccRecipients": [],
                        "bccRecipients": [],
                        "singleValueExtendedProperties": mark,
                    },
                    headers=IMMUTABLE_IDS,
                )
        await self.graph.request("POST", f"{mailbox}/messages/{segment(str(draft['id']))}/send", headers=IMMUTABLE_IDS)
        log.info("forward_sent", work_item=parsed.key)
        return {**answer, "message_id": draft.get("id"), "sent": True}

    async def file_attachment(self, key: str, attachment_id: str, folder: str | None) -> dict[str, Any]:
        """Files one attachment of the message into the document library, under the filing root and
        `folder`. Never overwrites: the same file already there is the filing made; another is refused."""
        drive = self.settings.filing_drive_id
        if drive is None:
            raise Refused("no document library is configured for filing (M365_DESK_FILING_DRIVE_ID)")
        if not _ATTACHMENT_ID.match(attachment_id):
            raise Refused("attachment_id is an id list_attachments gave")
        where = (folder or "").strip().strip("/")
        if where and not FOLDER.match(where):
            raise Refused("folder: up to six segments of letters, digits, spaces and . _ - ( ), never `..`")
        parsed = self._mail_only(key, "file_attachment")
        await self._refuse_flagged(key, "filed")
        try:
            attachment = await self.graph.request(
                "GET",
                f"{self._mailbox()}/messages/{segment(parsed.message_id)}/attachments/{segment(attachment_id)}",
                headers=IMMUTABLE_IDS,
            )
        except Failure as failure:
            if failure.code == "not_found":
                raise Refused(f"no attachment {attachment_id[:40]}… on the message {parsed.key}") from None
            raise
        if attachment.get("@odata.type") != FILE_ATTACHMENT:
            raise Refused("only a file attachment is filed (not an attached item nor a link)")
        size = attachment.get("size")
        if not isinstance(size, int) or size > MAX_FILED_BYTES:
            raise Refused(f"an attachment filed is at most {MAX_FILED_BYTES // (1024 * 1024)} MB")
        try:
            content = base64.b64decode(str(attachment.get("contentBytes") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise Failure("upstream_error", "Microsoft Graph gave an attachment that is not base64") from None
        name = file_name(mask(str(attachment.get("name") or "")))
        path = "/".join(p for p in (self.settings.filing_root, where, name) if p)
        item_path = f"/drives/{segment(drive)}/root:/{'/'.join(segment(p) for p in path.split('/'))}"
        answer = {"key": parsed.key, "attachment": name, "path": path}
        try:
            item = await self.graph.request(
                "PUT",
                f"{item_path}:/content",
                params={"@microsoft.graph.conflictBehavior": "fail"},
                content=content,
                headers={"Content-Type": str(attachment.get("contentType") or "application/octet-stream")},
            )
        except Failure as failure:
            if failure.status != 409:
                raise
            item = await self.graph.request("GET", item_path, params={"$select": "id,size,webUrl"})
            if item.get("size") != len(content):
                raise Refused(f"another file is already filed as {path}: nothing was overwritten") from None
            log.info("attachment_already_filed", work_item=parsed.key)
            return {**answer, "item_id": item.get("id"), "web_url": item.get("webUrl"), "filed": False}
        log.info("attachment_filed", work_item=parsed.key, size=len(content))
        return {**answer, "item_id": item.get("id"), "web_url": item.get("webUrl"), "filed": True}


def _echo(key: str) -> str:
    """The key a mirrored write answers with: the profile bounds it to 128, whatever the core sent."""
    return key[:MAX_KEY]


def _state_of_label(label: str | None) -> str | None:
    """The state a mirrored label names: `tranibor:triage` (or the former `choregos:triage`, from a core
    before 0.30.0) → `triage`; any other label as it is."""
    if not label:
        return None
    return label.split(":", 1)[1] if label.lower().startswith(("tranibor:", "choregos:")) else label


def _automatic(message: dict[str, Any]) -> bool:
    """An automatic message: `Auto-Submitted` other than `no` (RFC 3834), an out-of-office reply, a report."""
    for header in map(_dict, message.get("internetMessageHeaders") or []):
        name, value = str(header.get("name") or "").lower(), str(header.get("value") or "").strip().lower()
        if name == "auto-submitted" and value != "no":
            return True
    for prop in map(_dict, message.get("singleValueExtendedProperties") or []):
        if prop.get("id") == MESSAGE_CLASS and str(prop.get("value") or "").lower().startswith(_AUTOMATIC_CLASSES):
            return True
    return False


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _thread(channel: Channel, key: TeamsKey) -> str:
    """The Graph path of the thread's root message."""
    team, chan = segment(channel.team_id), segment(channel.channel_id)
    return f"/teams/{team}/channels/{chan}/messages/{segment(key.root_id)}"


def _text_action(key: str, text: str) -> str:
    """Without the platform's key (a direct call), the action is the key and the text, hashed."""
    return "text:" + hashlib.sha256(f"{key}\x1f{text}".encode()).hexdigest()[:32]
