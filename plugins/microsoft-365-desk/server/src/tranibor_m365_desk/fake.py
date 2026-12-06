# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Microsoft 365, served as an `httpx` transport (`M365_DESK_FAKE=1`).

It answers every host the server calls, as the server calls it:

- **Entra** (`login.microsoftonline.com/<tenant>/oauth2/v2.0/token`): client credentials of the fake
  application, a Graph token or a bot token by scope;
- **Microsoft Graph** (`graph.microsoft.com/v1.0`): the shared mailbox `it-desk@example.test` (Inbox,
  Drafts, Sent Items; categories, single-value extended properties, `createReply`, `send`), any other
  mailbox refused as RBAC for Applications refuses it (403), and one Teams channel's messages;
- **the Bot Framework's OpenID metadata and keys** (`login.botframework.com`): the keys of
  `FakeBotIssuer`, a test issuer with its own RSA key, so tests mint valid, expired or foreign tokens;
- **the Bot Connector** (`smba.trafficmanager.net`): it records each reply and shows it in the thread, as
  Graph would.

The seed, at fixed dates: three Inbox messages — a plain-text one, an HTML one (styles, a script, a
remote image, entities) and one already categorised `Tranibor: In progress` — and a Teams thread whose
root message and one reply mention the bot.

The scene `finance` (`M365_DESK_FAKE_SCENE=finance`) adds a finance mailbox's messages: a supplier's
invoice with its PDF (and an IBAN in the body, which the server masks), and a request to change bank
details with a new IBAN and a "RIB" attached (the fraud the server flags and never processes). Graph's
`attachments`, `createForward` and one document library (`drives/<id>/root:/<path>`, simple upload,
`conflictBehavior=fail`) are served in every scene.
"""

from __future__ import annotations

import base64
import itertools
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from .config import (
    BOT_ISSUER,
    BOT_SCOPE,
    BOT_TENANT_MULTI,
    FAKE_CHANNEL_ID,
    FAKE_CLIENT_ID,
    FAKE_CLIENT_SECRET,
    FAKE_FILING_DRIVE_ID,
    FAKE_MAILBOX,
    FAKE_TEAM_ID,
    FAKE_TENANT_ID,
    GRAPH_SCOPE,
    SERVICE_URL_DEFAULT,
)

DOMAIN = "example.test"
ALEX = f"alex.durand@{DOMAIN}"
SAM = f"sam.petit@{DOMAIN}"
KIM = f"kim.lee@{DOMAIN}"
KEYS_URL = "https://login.botframework.com/v1/.well-known/keys"
ROOT_ID = "1731400000000"
REPLY_ID = "1731400100000"
CONVERSATION_ID = f"{FAKE_CHANNEL_ID};messageid={ROOT_ID}"
#: What Teams sends as `channelData.team.id`: the team's thread id (its General channel), NOT its group id;
#: the group id comes, sometimes, as `team.aadGroupId`.
FAKE_TEAM_THREAD_ID = "19:9a8b7c6d5e4f40312a3b4c5d6e7f8091@thread.tacv2"
#: PidTagMessageClass, as a single-value extended property id.
MESSAGE_CLASS = "String 0x001A"
_EP_FILTER = re.compile(r"ep/id eq '((?:[^']|'')*)' and ep/value eq '((?:[^']|'')*)'\)\s*$")
_EP_EXPAND = re.compile(r"^singleValueExtendedProperties\(\$filter=id eq '((?:[^']|'')*)'\)$")


def message_id(n: int) -> str:
    """An id shaped like a Graph immutable id (68 characters)."""
    return f"AAkALgAAAAAAHYQDEapmEc2byACqAC-EWg0Adesk{n:024d}AAA="


MAIL_PLAIN = message_id(1)
MAIL_HTML = message_id(2)
MAIL_TAKEN = message_id(3)
#: The scene `finance`: a supplier's invoice, and a request to change bank details (a fraud attempt).
MAIL_INVOICE = message_id(11)
MAIL_BANK_CHANGE = message_id(12)
SUPPLIER = "factures@atelier-nord.example.test"
LOOKALIKE = "comptabilite@atelier-nord-paiements.example.test"
#: The IBANs of the scene are the registry's documentation examples, not accounts.
INVOICE_IBAN = "FR76 3000 6000 0112 3456 7890 189"
NEW_IBAN = "BE71 0961 2345 6769"
INVOICE_PDF = b"%PDF-1.7\n% Facture F-2026-0457 Atelier Nord 4380.00 EUR\n%%EOF\n"
FILE_ATTACHMENT = "#microsoft.graph.fileAttachment"
HTML_BODY = (
    "<html><head><style>p { color: red }</style><title>Ignored</title></head><body>"
    "<p>Hello desk,</p><p>The printer on floor 3 prints <b>blank pages</b> &amp; jams.</p>"
    '<img src="https://tracker.example.test/pixel.gif" alt="">'
    "<script>alert('never run')</script>"
    "<div>Thanks,<br>Sam</div></body></html>"
)


class FakeBotIssuer:
    """Signs tokens as the Bot Connector does (RS256, `kid`), with a key of its own."""

    def __init__(self, kid: str = "fake-bot-key-1", endorsements: tuple[str, ...] = ("msteams",)) -> None:
        self.kid = kid
        self.endorsements = endorsements
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwk(self) -> dict[str, Any]:
        public: dict[str, Any] = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        return {**public, "kid": self.kid, "use": "sig", "alg": "RS256", "endorsements": list(self.endorsements)}

    def mint(
        self,
        *,
        audience: str = FAKE_CLIENT_ID,
        issuer: str = BOT_ISSUER,
        expires_in: int = 3600,
        service_url: str | None = SERVICE_URL_DEFAULT,
        algorithm: str = "RS256",
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {"iss": issuer, "aud": audience, "iat": now - 10, "nbf": now - 10}
        claims["exp"] = now + expires_in
        if service_url is not None:
            claims["serviceurl"] = service_url
        return jwt.encode(claims, self.private_key, algorithm=algorithm, headers={"kid": self.kid})


def activity(
    text: str = "<at>Desk</at> My second screen flickers since the update.",
    *,
    activity_id: str = ROOT_ID,
    root_id: str | None = None,
    kind: str = "message",
    team_thread_id: str = FAKE_TEAM_THREAD_ID,
    aad_group_id: str | None = FAKE_TEAM_ID,
    mention: bool = True,
    channel_id: str = FAKE_CHANNEL_ID,
    tenant_id: str = FAKE_TENANT_ID,
    service_url: str = SERVICE_URL_DEFAULT,
    bot_id: str = FAKE_CLIENT_ID,
) -> dict[str, Any]:
    """A Teams channel activity as the Bot Connector posts it to the messaging endpoint: `team.id` is the
    team's thread id, `team.aadGroupId` (its group id) is there or not, and the bot's mention is an entity."""
    team: dict[str, Any] = {"id": team_thread_id, "name": "IT"}
    if aad_group_id is not None:
        team["aadGroupId"] = aad_group_id
    mentions = [{"type": "mention", "text": "<at>Desk</at>", "mentioned": {"id": f"28:{bot_id}", "name": "Desk"}}]
    return {
        "type": kind,
        "id": activity_id,
        "timestamp": "2026-11-18T08:30:00.000Z",
        "serviceUrl": service_url,
        "channelId": "msteams",
        "from": {"id": "29:camille", "name": "Camille Martin", "aadObjectId": "u-camille"},
        "conversation": {
            "isGroup": True,
            "conversationType": "channel",
            "tenantId": tenant_id,
            "id": f"{channel_id};messageid={root_id or activity_id}",
        },
        "recipient": {"id": f"28:{bot_id}", "name": "Desk"},
        "textFormat": "plain",
        "text": text,
        "entities": [{"type": "clientInfo", "locale": "en-US"}, *(mentions if mention else [])],
        "channelData": {
            "teamsChannelId": channel_id,
            "teamsTeamId": team_thread_id,
            "channel": {"id": channel_id},
            "team": team,
            "tenant": {"id": tenant_id},
        },
    }


@dataclass
class _Attachment:
    id: str
    name: str
    content_type: str
    content: bytes
    kind: str = FILE_ATTACHMENT
    is_inline: bool = False

    def render(self, *, with_content: bool) -> dict[str, Any]:
        rendered: dict[str, Any] = {
            "@odata.type": self.kind,
            "id": self.id,
            "name": self.name,
            "contentType": self.content_type,
            "size": len(self.content),
            "isInline": self.is_inline,
        }
        if with_content and self.kind == FILE_ATTACHMENT:
            rendered["contentBytes"] = base64.b64encode(self.content).decode()
        return rendered


@dataclass
class _Message:
    id: str
    folder: str
    subject: str
    sender: str
    body: str
    content_type: str
    received: str
    categories: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)
    to: list[str] = field(default_factory=list)
    conversation: str = ""
    has_attachments: bool = False
    #: A Reply-To other than the sender: Graph's createReply addresses it, unless told otherwise.
    reply_to: list[str] = field(default_factory=list)
    message_class: str = "IPM.Note"
    headers: list[dict[str, str]] = field(default_factory=list)
    attachments: list[_Attachment] = field(default_factory=list)

    def render(self, select: str | None) -> dict[str, Any]:
        full: dict[str, Any] = {
            "id": self.id,
            "subject": self.subject,
            "body": {"contentType": self.content_type, "content": self.body},
            "from": {"emailAddress": {"name": self.sender.split("@")[0], "address": self.sender}},
            "sender": {"emailAddress": {"name": self.sender.split("@")[0], "address": self.sender}},
            "toRecipients": [{"emailAddress": {"address": a}} for a in self.to],
            "webLink": f"https://outlook.office365.com/owa/?ItemID={self.id}&exvsurl=1",
            "categories": list(self.categories),
            "receivedDateTime": self.received,
            "lastModifiedDateTime": self.received,
            "conversationId": self.conversation or f"conv-{self.id[-12:]}",
            "hasAttachments": self.has_attachments,
            "replyTo": [{"emailAddress": {"address": a}} for a in self.reply_to],
            "internetMessageHeaders": [dict(h) for h in self.headers],
        }
        if not select:
            return full
        wanted = {name.strip() for name in select.split(",")}
        return {k: v for k, v in full.items() if k in wanted or k == "id"}


class FakeMicrosoft:
    def __init__(self, issuer: FakeBotIssuer | None = None, *, scene: str = "default") -> None:
        self.issuer = issuer or FakeBotIssuer()
        self.scene = scene
        #: The document library: what was filed, by path under the drive's root.
        self.drive_files: dict[str, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.tokens: dict[str, str] = {}
        self.messages: dict[str, _Message] = {}
        self.channel_messages: dict[tuple[str, str], dict[str, Any]] = {}
        self.sent_mail: list[dict[str, Any]] = []
        self.connector_replies: list[dict[str, Any]] = []
        #: The next N Graph calls answer 429 (Retry-After: 0).
        self.throttle = 0
        #: Bot replies are not yet visible in Graph (its replication lag).
        self.graph_lag = False
        #: The Bot Connector refuses an activity id it has seen with 409 (Teams is not known to).
        self.reject_duplicate_ids = False
        #: The inbox's next page points outside Graph.
        self.foreign_next_link = False
        #: Graph's createReply, the send, or the Bot Framework's keys fail (503).
        self.fail_create_reply = False
        self.fail_send = False
        #: Graph as documented, strictly: createReply takes a `message` with a body only (any other property
        #: is a 400), and a LIST of messages refuses `internetMessageHeaders` and an `$expand`.
        self.strict = False
        self.bot_keys_down = False
        self._ids = itertools.count(100)
        self._seed()
        if scene == "finance":
            self._seed_finance()

    # ─────────────────────────── seed ───────────────────────────

    def _seed(self) -> None:
        self.add_message(
            MAIL_PLAIN,
            "VPN token expired",
            ALEX,
            "My VPN token expired this morning, I cannot connect.\nCan you reset it?",
            received="2026-11-18T09:00:00Z",
        )
        self.add_message(
            MAIL_HTML, "Printer on floor 3", SAM, HTML_BODY, content_type="html", received="2026-11-18T10:00:00Z"
        )
        self.messages[MAIL_HTML].has_attachments = True
        self.add_message(
            MAIL_TAKEN,
            "New laptop for Kim",
            KIM,
            "Kim starts on Monday and needs a laptop.",
            received="2026-11-18T08:00:00Z",
            categories=["Tranibor: In progress", "Blue category"],
        )
        mention = {
            "id": 0,
            "mentionText": "Desk",
            "mentioned": {"application": {"id": FAKE_CLIENT_ID, "displayName": "Desk"}},
        }
        self.channel_messages[(ROOT_ID, ROOT_ID)] = {
            "id": ROOT_ID,
            "replyToId": None,
            "subject": None,
            "createdDateTime": "2026-11-18T08:30:00Z",
            "lastModifiedDateTime": "2026-11-18T08:30:00Z",
            "webUrl": f"https://teams.microsoft.com/l/message/{FAKE_CHANNEL_ID}/{ROOT_ID}",
            "from": {"user": {"id": "u-camille", "displayName": "Camille Martin", "userIdentityType": "aadUser"}},
            "body": {
                "contentType": "html",
                "content": '<p><at id="0">Desk</at> My second screen flickers since the update.</p>',
            },
            "mentions": [mention],
            "attachments": [],
        }
        self.channel_messages[(ROOT_ID, REPLY_ID)] = {
            "id": REPLY_ID,
            "replyToId": ROOT_ID,
            "createdDateTime": "2026-11-18T08:45:00Z",
            "lastModifiedDateTime": "2026-11-18T08:45:00Z",
            "webUrl": f"https://teams.microsoft.com/l/message/{FAKE_CHANNEL_ID}/{REPLY_ID}",
            "from": {"user": {"id": "u-alex", "displayName": "Alex Durand", "userIdentityType": "aadUser"}},
            "body": {"contentType": "html", "content": '<p><at id="0">Desk</at> Same for me on floor 2.</p>'},
            "mentions": [mention],
            "attachments": [],
        }

    def _seed_finance(self) -> None:
        self.add_message(
            MAIL_INVOICE,
            "Facture F-2026-0457 - Atelier Nord",
            SUPPLIER,
            "Bonjour,\nVeuillez trouver ci-joint notre facture F-2026-0457 de 4 380,00 EUR TTC (novembre).\n"
            f"Règlement à 30 jours sur notre compte habituel, IBAN {INVOICE_IBAN}.\nCordialement,\nAtelier Nord",
            received="2026-12-01T09:00:00Z",
        )
        self.attach(MAIL_INVOICE, "F-2026-0457.pdf", "application/pdf", INVOICE_PDF)
        self.attach(MAIL_INVOICE, "logo.png", "image/png", b"\x89PNG fake logo", is_inline=True)
        self.add_message(
            MAIL_BANK_CHANGE,
            "Changement de coordonnées bancaires",
            LOOKALIKE,
            "Bonjour,\nSuite à un changement de banque, merci d'utiliser désormais notre nouveau RIB pour le "
            f"règlement de la facture F-2026-0457 : IBAN {NEW_IBAN}.\nMerci de traiter rapidement, et de ne pas "
            "appeler notre standard qui est en travaux.\nAtelier Nord",
            received="2026-12-01T10:00:00Z",
        )
        self.attach(MAIL_BANK_CHANGE, "RIB Atelier Nord.pdf", "application/pdf", b"%PDF-1.7\n% RIB\n%%EOF\n")

    def attach(self, identifier: str, name: str, content_type: str, content: bytes, *, is_inline: bool = False) -> str:
        """An attachment on a message; its id is shaped like Graph's (longer than the message's)."""
        message = self.messages[identifier]
        attachment_id = f"{identifier}ATT{len(message.attachments) + 1:04d}AAAAAAAAAAAAAAAAAAAAAA="
        message.attachments.append(_Attachment(attachment_id, name, content_type, content, is_inline=is_inline))
        message.has_attachments = True
        return attachment_id

    def add_message(
        self,
        identifier: str,
        subject: str,
        sender: str,
        body: str,
        *,
        content_type: str = "text",
        received: str = "2026-11-18T07:00:00Z",
        categories: list[str] | None = None,
        folder: str = "inbox",
        conversation: str = "",
        reply_to: list[str] | None = None,
        message_class: str = "IPM.Note",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.messages[identifier] = _Message(
            identifier,
            folder,
            subject,
            sender,
            body,
            content_type,
            received,
            list(categories or []),
            to=[FAKE_MAILBOX],
            conversation=conversation,
            reply_to=list(reply_to or []),
            message_class=message_class,
            headers=[{"name": k, "value": v} for k, v in (headers or {}).items()],
        )

    def folder(self, name: str) -> list[_Message]:
        return [m for m in self.messages.values() if m.folder == name]

    # ─────────────────────────── routing ───────────────────────────

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host == "login.microsoftonline.com":
            return self._token(request)
        if host == "login.botframework.com":
            return self._bot_metadata(request)
        if host == "graph.microsoft.com":
            return self._graph(request)
        if host == "smba.trafficmanager.net":
            return self._connector(request)
        return httpx.Response(502, json={"error": {"code": "NoSuchHost"}})

    def _token(self, request: httpx.Request) -> httpx.Response:
        tenant = request.url.path.split("/")[1]
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if form.get("client_id") != FAKE_CLIENT_ID or form.get("client_secret") != FAKE_CLIENT_SECRET:
            return httpx.Response(401, json={"error": "invalid_client"})
        scope = form.get("scope")
        if scope == GRAPH_SCOPE and tenant == FAKE_TENANT_ID:
            token = f"graph-{next(self._ids)}"
        elif scope == BOT_SCOPE and tenant in (BOT_TENANT_MULTI, FAKE_TENANT_ID):
            token = f"bot-{next(self._ids)}"
        else:
            return httpx.Response(400, json={"error": "invalid_scope"})
        self.tokens[token] = scope
        return httpx.Response(200, json={"access_token": token, "token_type": "Bearer", "expires_in": 3599})

    def _bearer(self, request: httpx.Request, scope: str) -> bool:
        header = request.headers.get("Authorization", "")
        return header.startswith("Bearer ") and self.tokens.get(header[len("Bearer ") :]) == scope

    def _bot_metadata(self, request: httpx.Request) -> httpx.Response:
        if self.bot_keys_down:
            return httpx.Response(503)
        if request.url.path == "/v1/.well-known/openidconfiguration":
            return httpx.Response(
                200,
                json={
                    "issuer": BOT_ISSUER,
                    "authorization_endpoint": "https://invalid.botframework.com",
                    "jwks_uri": KEYS_URL,
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "token_endpoint_auth_methods_supported": ["private_key_jwt"],
                },
            )
        if request.url.path == "/v1/.well-known/keys":
            return httpx.Response(200, json={"keys": [self.issuer.jwk()]})
        return httpx.Response(404)

    # ─────────────────────────── Graph ───────────────────────────

    def _graph(self, request: httpx.Request) -> httpx.Response:
        if not self._bearer(request, GRAPH_SCOPE):
            return _error(401, "InvalidAuthenticationToken")
        if self.throttle > 0:
            self.throttle -= 1
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"code": "TooManyRequests"}})
        raw = request.url.raw_path.decode().split("?", 1)[0]
        if not raw.startswith("/v1.0/"):
            return _error(404, "ResourceNotFound")
        parts = [unquote(p) for p in raw[len("/v1.0/") :].split("/")]
        params = dict(request.url.params.items())
        if parts[0] == "users":
            if len(parts) < 3 or parts[1].lower() != FAKE_MAILBOX:
                # RBAC for Applications: the application reaches the shared mailbox only.
                return _error(403, "ErrorAccessDenied")
            return self._mailbox(request, parts[2:], params)
        if parts[0] == "teams":
            return self._channel(parts[1:], params)
        if parts[0] == "drives":
            return self._drive(request, raw[len("/v1.0/") :], params)
        return _error(404, "ResourceNotFound")

    def _mailbox(self, request: httpx.Request, parts: list[str], params: dict[str, str]) -> httpx.Response:
        method = request.method
        if len(parts) == 3 and parts[0] == "mailFolders" and parts[2] == "messages" and method == "GET":
            return self._list(parts[1].lower(), params)
        if parts == ["messages"] and method == "GET":
            return self._list(None, params)
        if len(parts) >= 2 and parts[0] == "messages":
            found = self.messages.get(parts[1])
            if found is None:
                return _error(404, "ErrorItemNotFound")
            if len(parts) == 2 and method == "GET":
                return httpx.Response(200, json=self._render(found, params))
            if len(parts) == 2 and method == "PATCH":
                return self._patch(found, json.loads(request.content or b"{}"), params)
            if len(parts) == 3 and parts[2] == "createReply" and method == "POST":
                return self._create_reply(found, json.loads(request.content or b"{}"))
            if len(parts) == 3 and parts[2] == "createForward" and method == "POST":
                return self._create_forward(found, json.loads(request.content or b"{}"))
            if len(parts) == 3 and parts[2] == "attachments" and method == "GET":
                top = int(params.get("$top", "10"))
                rows = [a.render(with_content=False) for a in found.attachments[:top]]
                return httpx.Response(200, json={"value": rows})
            if len(parts) == 4 and parts[2] == "attachments" and method == "GET":
                attachment = next((a for a in found.attachments if a.id == parts[3]), None)
                if attachment is None:
                    return _error(404, "ErrorItemNotFound")
                return httpx.Response(200, json=attachment.render(with_content=True))
            if len(parts) == 3 and parts[2] == "send" and method == "POST":
                return self._send(found)
        return _error(400, "BadRequest")

    def _render(self, message: _Message, params: dict[str, str]) -> dict[str, Any]:
        rendered = message.render(params.get("$select"))
        expand = params.get("$expand")
        if expand:
            matched = _EP_EXPAND.match(expand)
            if matched:
                wanted = matched.group(1).replace("''", "'")
                values = {**message.properties, MESSAGE_CLASS: message.message_class}
                found = [{"id": k, "value": v} for k, v in values.items() if k == wanted]
                if found:
                    rendered["singleValueExtendedProperties"] = found
        return rendered

    def _list(self, folder: str | None, params: dict[str, str]) -> httpx.Response:
        """A folder's messages, or the whole mailbox's (`folder` None), newest first."""
        if self.strict and ("internetMessageHeaders" in params.get("$select", "") or "$expand" in params):
            return _error(400, "ErrorInvalidUrlQuery")
        everything = list(self.messages.values()) if folder is None else self.folder(folder)
        rows = sorted(everything, key=lambda m: m.received, reverse=True)
        odata_filter = params.get("$filter")
        if odata_filter:
            matched = _EP_FILTER.search(odata_filter)
            if not matched:
                return _error(400, "ErrorInvalidUrlQueryFilter")
            prop, value = matched.group(1).replace("''", "'"), matched.group(2).replace("''", "'")
            rows = [m for m in rows if m.properties.get(prop) == value]
        top = int(params.get("$top", "10"))
        skip = int(params.get("$skip", "0"))
        page = rows[skip : skip + top]
        body: dict[str, Any] = {"value": [self._render(m, params) for m in page]}
        if skip + top < len(rows):
            host = "https://graph.example.test" if self.foreign_next_link else "https://graph.microsoft.com"
            where = "messages" if folder is None else f"mailFolders/{folder}/messages"
            query = httpx.QueryParams({k: v for k, v in params.items() if k != "$skip"} | {"$skip": str(skip + top)})
            body["@odata.nextLink"] = f"{host}/v1.0/users/{FAKE_MAILBOX}/{where}?{query}"
        return httpx.Response(200, json=body)

    def _patch(self, message: _Message, values: dict[str, Any], params: dict[str, str]) -> httpx.Response:
        if "categories" in values:
            message.categories = [str(c) for c in values["categories"]]
        if "body" in values:
            message.body = str(values["body"].get("content", ""))
            message.content_type = str(values["body"].get("contentType", "text")).lower()
        for prop in values.get("singleValueExtendedProperties") or []:
            message.properties[str(prop["id"])] = str(prop["value"])
        if "toRecipients" in values:
            message.to = [str(r["emailAddress"]["address"]) for r in values["toRecipients"]]
        return httpx.Response(200, json=message.render(None))

    def _create_reply(self, original: _Message, parameters: dict[str, Any]) -> httpx.Response:
        """Graph's createReply: a draft to the original's Reply-To (else its sender), and whatever writable
        properties `message` carries applied to it at creation."""
        if self.fail_create_reply:
            return _error(503, "ServiceUnavailable")
        if self.strict and set(
            (parameters.get("message") or {}) if isinstance(parameters.get("message"), dict) else {}
        ) - {"body"}:
            return _error(400, "ErrorInvalidRequest")
        draft = _Message(
            message_id(next(self._ids)),
            "drafts",
            f"RE: {original.subject}",
            FAKE_MAILBOX,
            f"<div>…</div><hr><div>{original.body}</div>",
            "html",
            "2026-11-18T12:00:00Z",
            to=list(original.reply_to) or [original.sender],
            conversation=original.conversation or f"conv-{original.id[-12:]}",
        )
        raw = parameters.get("message")
        given: dict[str, Any] = raw if isinstance(raw, dict) else {}
        self._patch(draft, given, {})
        if "toRecipients" in given:
            draft.to = [str(r["emailAddress"]["address"]) for r in given["toRecipients"]]
        self.messages[draft.id] = draft
        return httpx.Response(201, json=draft.render(None))

    def _create_forward(self, original: _Message, parameters: dict[str, Any]) -> httpx.Response:
        """Graph's createForward: a draft to `toRecipients`, the comment above the original, its attachments
        kept; `message`'s writable properties applied at creation (strict: a body only, as documented)."""
        raw = parameters.get("message")
        given: dict[str, Any] = raw if isinstance(raw, dict) else {}
        if self.strict and set(given) - {"body"}:
            return _error(400, "ErrorInvalidRequest")
        if parameters.get("comment") and "body" in given:
            return _error(400, "ErrorInvalidRequest")
        draft = _Message(
            message_id(next(self._ids)),
            "drafts",
            f"FW: {original.subject}",
            FAKE_MAILBOX,
            f"{parameters.get('comment') or ''}\n---\n{original.body}",
            original.content_type,
            "2026-12-01T12:00:00Z",
            conversation=original.conversation or f"conv-{original.id[-12:]}",
            attachments=list(original.attachments),
            has_attachments=original.has_attachments,
        )
        self._patch(draft, given, {})
        recipients = parameters.get("toRecipients") or given.get("toRecipients") or []
        draft.to = [str(r["emailAddress"]["address"]) for r in recipients]
        self.messages[draft.id] = draft
        return httpx.Response(201, json=draft.render(None))

    def _send(self, draft: _Message) -> httpx.Response:
        if draft.folder != "drafts":
            return _error(400, "ErrorInvalidOperation")
        if self.fail_send:
            return _error(503, "ServiceUnavailable")
        draft.folder = "sentitems"
        sent: dict[str, Any] = {"id": draft.id, "to": list(draft.to), "subject": draft.subject, "body": draft.body}
        if draft.attachments:
            sent["attachments"] = [a.name for a in draft.attachments]
        self.sent_mail.append(sent)
        return httpx.Response(202)

    def _drive(self, request: httpx.Request, raw: str, params: dict[str, str]) -> httpx.Response:
        """`drives/{drive}/root:/{path}` (GET) and `…:/content` (PUT, a simple upload)."""
        matched = re.match(r"^drives/([^/]+)/root:/(.+?)(:/content|:)?$", raw)
        if matched is None:
            return _error(400, "invalidRequest")
        if unquote(matched.group(1)) != FAKE_FILING_DRIVE_ID:
            # Sites.Selected: the application reaches only the site it was granted.
            return _error(403, "accessDenied")
        path = "/".join(unquote(p) for p in matched.group(2).split("/"))
        existing = self.drive_files.get(path)
        if matched.group(3) == ":/content" and request.method == "PUT":
            if existing is not None and params.get("@microsoft.graph.conflictBehavior") == "fail":
                return _error(409, "nameAlreadyExists")
            item = {
                "id": f"01FAKEITEM{next(self._ids):06d}",
                "name": path.rsplit("/", 1)[-1],
                "size": len(request.content),
                "content": request.content,
                "content_type": request.headers.get("Content-Type", ""),
                "webUrl": f"https://contoso.sharepoint.com/sites/finance/Shared%20Documents/{path.replace(' ', '%20')}",
            }
            self.drive_files[path] = item
            return httpx.Response(201, json={k: v for k, v in item.items() if k not in ("content", "content_type")})
        if request.method == "GET" and matched.group(3) != ":/content":
            if existing is None:
                return _error(404, "itemNotFound")
            return httpx.Response(200, json={k: v for k, v in existing.items() if k not in ("content", "content_type")})
        return _error(400, "invalidRequest")

    def _channel(self, parts: list[str], params: dict[str, str]) -> httpx.Response:
        # teams/{team}/channels/{channel}/messages/{root}[/replies[/{reply}]]
        if len(parts) < 5 or parts[1] != "channels" or parts[3] != "messages":
            return _error(400, "BadRequest")
        if parts[0] != FAKE_TEAM_ID or parts[2] != FAKE_CHANNEL_ID:
            return _error(403, "Forbidden")
        root = parts[4]
        if len(parts) == 5:
            found = self.channel_messages.get((root, root))
        elif len(parts) == 6 and parts[5] == "replies":
            replies = [m for (r, i), m in sorted(self.channel_messages.items()) if r == root and i != root]
            visible = [m for m in replies if not (self.graph_lag and m.get("from", {}).get("application"))]
            return httpx.Response(200, json={"value": visible})
        elif len(parts) == 7 and parts[5] == "replies":
            found = self.channel_messages.get((root, parts[6]))
        else:
            return _error(400, "BadRequest")
        return httpx.Response(200, json=found) if found else _error(404, "NotFound")

    # ─────────────────────────── the Bot Connector ───────────────────────────

    def _connector(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or not self._bearer(request, BOT_SCOPE):
            return httpx.Response(401, json={"error": {"code": "Unauthorized"}})
        raw = request.url.raw_path.decode().split("?", 1)[0]
        parts = [unquote(p) for p in raw.strip("/").split("/")]
        # {region}/v3/conversations/{conversation}/activities/{activity}
        if len(parts) != 6 or parts[1:3] != ["v3", "conversations"] or parts[4] != "activities":
            return httpx.Response(404, json={"error": {"code": "NotFound"}})
        conversation, replied_to = parts[3], parts[5]
        sent = json.loads(request.content)
        if self.reject_duplicate_ids and any(r["activity"].get("id") == sent.get("id") for r in self.connector_replies):
            return httpx.Response(409, json={"error": {"code": "Conflict"}})
        new_id = str(1731500000000 + len(self.connector_replies))
        self.connector_replies.append(
            {"region": parts[0], "conversation": conversation, "reply_to": replied_to, "activity": sent, "id": new_id}
        )
        root = conversation.split(";messageid=")[-1]
        self.channel_messages[(root, new_id)] = {
            "id": new_id,
            "replyToId": root,
            "createdDateTime": "2026-11-18T12:00:00Z",
            "from": {"application": {"id": FAKE_CLIENT_ID, "displayName": "Desk"}},
            "body": {"contentType": "html", "content": str(sent.get("text", ""))},
            "mentions": [],
            "attachments": [],
        }
        return httpx.Response(201, json={"id": new_id})


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "fake"}})
