# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` and its sealed `secret_fields`
(`servers/desk.yaml`). At least one intake channel is configured: the shared mailbox
(`M365_DESK_MAILBOX`), the Teams channels (`M365_DESK_TEAMS`), or both.

The hosts the server talks to are fixed, not configurable: an administrator cannot point the
application's credentials at another host. The one exception is the Bot Connector's service URL, which
must stay on `smba.trafficmanager.net` (the egress the declaration allows).

`M365_DESK_FAKE=1` replaces Microsoft 365 with a seeded in-memory tenant (`fake.py`), so tests and demos
need no account. `TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on
every call. The server refuses to start without it, except on the fake tenant with
`TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local demo.

The core names the pod's variable `TRANIBOR_SERVER_TOKEN` since its `TRANIBOR_*` rename (core ADR 0176,
S75-04); an older core sets `CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (and
`CHOREGOS_SERVER_INSECURE_DEV` likewise).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, model_validator

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


GRAPH_URL = "https://graph.microsoft.com/v1.0"
LOGIN_URL = "https://login.microsoftonline.com"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
#: The Bot Framework: the tokens it signs (inbound), and the scope of the bot's own token (outbound).
BOT_OPENID_URL = "https://login.botframework.com/v1/.well-known/openidconfiguration"
BOT_KEYS_HOST = "login.botframework.com"
BOT_ISSUER = "https://api.botframework.com"
BOT_SCOPE = "https://api.botframework.com/.default"
#: A multi-tenant bot gets its token from this tenant, said explicitly; a single-tenant bot (Azure Bot's
#: default type) from its own, the application's `tenant_id`, when `bot_tenant_id` is empty.
BOT_TENANT_MULTI = "botframework.com"
#: The Bot Connector hosts a reply may be sent to (the egress of `servers/desk.yaml`).
SERVICE_HOSTS = frozenset({"smba.trafficmanager.net"})
SERVICE_URL_DEFAULT = "https://smba.trafficmanager.net/teams/"
START_LABEL_DEFAULT = "agent-ready"

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
#: A Teams channel id: `19:<id>@thread.tacv2` (or `@thread.skype` for older channels).
CHANNEL_ID = re.compile(r"^19:[A-Za-z0-9_-]{1,64}@thread\.(?:tacv2|skype)$")
MAILBOX = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,63}$")
LABEL = re.compile(r"^[A-Za-z0-9 ._:/-]{1,64}$")

#: The fake tenant (`M365_DESK_FAKE=1`): nothing here is a secret, everything lives in memory.
FAKE_TENANT_ID = "00000000-0000-4000-8000-00000000d35c"
FAKE_CLIENT_ID = "11111111-1111-4111-8111-111111111111"
FAKE_CLIENT_SECRET = "fake-client-secret"  # noqa: S105 - the fake tenant's own credential, not a secret
FAKE_MAILBOX = "it-desk@example.test"
FAKE_TEAM_ID = "22222222-2222-4222-8222-222222222222"
FAKE_CHANNEL_ID = "19:4f1c2a9b7d3e4c5f8a6b0c1d2e3f4a5b@thread.tacv2"
#: A finance mailbox's settings on the fake tenant (scene `finance` seeds its messages; the default scene's
#: tests never see them).
FAKE_CATEGORIES = ("Supplier invoice", "Customer claim", "Payment reminder", "Other")
FAKE_FORWARD_TO = ("collect@invoices.example.test",)
FAKE_FILING_DRIVE_ID = "b!fakeFinanceDrive0000000001"
FAKE_SCENES = ("default", "finance")
FILING_ROOT_DEFAULT = "Mailbox attachments"
MAX_CATEGORIES = 20
MAX_FORWARD_TO = 10
#: A classification category: words a person reads in Outlook, never the platform's own prefix.
CATEGORY = re.compile(r"^[^\x00-\x1f,;]{1,64}$")
DRIVE_ID = re.compile(r"^b![A-Za-z0-9_-]{10,200}$")
#: A folder path under the filing root: segments of letters, digits, spaces and . _ - ( ), never `..`.
FOLDER = re.compile(r"^(?!.*(?:^|/)\.{1,2}(?:/|$))[\w .()-]{1,100}(?:/[\w .()-]{1,100}){0,5}$")


class Channel(BaseModel):
    """A Teams channel whose bot mentions become work items."""

    model_config = ConfigDict(frozen=True)

    team_id: str
    channel_id: str

    @model_validator(mode="after")
    def _shape(self) -> Channel:
        if not GUID.match(self.team_id):
            raise ValueError(f"team_id {self.team_id!r} is not a team's group id (a GUID)")
        if not CHANNEL_ID.match(self.channel_id):
            raise ValueError(f"channel_id {self.channel_id!r} is not a channel id (19:…@thread.tacv2)")
        return self


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str
    client_id: str
    client_secret: SecretStr
    #: The shared mailbox read and answered (Graph application permissions, scoped to it by RBAC).
    mailbox: str | None = None
    #: The Teams channels the bot answers in.
    teams: tuple[Channel, ...] = ()
    #: The bot's Microsoft App ID: the audience of the tokens the Bot Connector signs. The same Entra
    #: application as `client_id` unless said otherwise; its secret is `client_secret`.
    bot_app_id: str | None = None
    #: Where the bot gets its token: `None` for a single-tenant bot (`tenant_id`, the Azure Bot default),
    #: `botframework.com` for a multi-tenant one, or a single-tenant bot's tenant id said explicitly.
    bot_tenant_id: str | None = None
    #: Where replies go when no verified activity of the conversation told the server its own.
    service_url: str = SERVICE_URL_DEFAULT
    #: The label a work item carries while nobody took it (the project's start label).
    start_label: str = START_LABEL_DEFAULT
    #: A finance mailbox: the categories `set_category` may put on a message (none: the tool is refused).
    categories: tuple[str, ...] = ()
    #: The only addresses `forward` may send to, e.g. an accounting system's collection mailbox.
    forward_to: tuple[str, ...] = ()
    #: The document library `file_attachment` files into (Graph `Sites.Selected` on its site), and the folder
    #: under which every filed attachment goes.
    filing_drive_id: str | None = None
    filing_root: str = FILING_ROOT_DEFAULT
    #: The fake tenant's scene: `default`, or `finance` (a finance mailbox's messages).
    scene: str = "default"
    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake tenant only.
    insecure_dev: bool = False

    @model_validator(mode="after")
    def _coherent(self) -> Settings:
        if not GUID.match(self.tenant_id):
            raise ValueError("M365_DESK_TENANT_ID must be the tenant's id (a GUID)")
        if not GUID.match(self.client_id):
            raise ValueError("M365_DESK_CLIENT_ID must be the application (client) id (a GUID)")
        if not self.client_secret.get_secret_value():
            raise ValueError("M365_DESK_CLIENT_SECRET is required")
        if self.mailbox is None and not self.teams:
            raise ValueError("configure at least one channel: M365_DESK_MAILBOX, M365_DESK_TEAMS, or both")
        if self.mailbox is not None and not MAILBOX.match(self.mailbox):
            raise ValueError("M365_DESK_MAILBOX must be the shared mailbox's address")
        if self.bot_app_id is not None and not GUID.match(self.bot_app_id):
            raise ValueError("M365_DESK_BOT_APP_ID must be the bot's Microsoft App ID (a GUID)")
        if self.bot_tenant_id not in (None, BOT_TENANT_MULTI) and not GUID.match(self.bot_tenant_id):
            raise ValueError(
                "M365_DESK_BOT_TENANT_ID is empty (a single-tenant bot in tenant_id), botframework.com "
                "(a multi-tenant bot) or the single-tenant bot's tenant id"
            )
        if not allowed_service_url(self.service_url):
            raise ValueError(f"M365_DESK_SERVICE_URL must be an https URL on {', '.join(sorted(SERVICE_HOSTS))}")
        if not LABEL.match(self.start_label):
            raise ValueError("M365_DESK_START_LABEL: 1-64 letters, digits, spaces and . _ : / -")
        if len(self.categories) > MAX_CATEGORIES:
            raise ValueError(f"M365_DESK_CATEGORIES: at most {MAX_CATEGORIES} categories")
        for category in self.categories:
            if not CATEGORY.match(category) or category.split(":", 1)[0].strip().lower() in ("tranibor", "choregos"):
                raise ValueError(f"M365_DESK_CATEGORIES: {category!r} is not a category a person can be given")
        if len(self.forward_to) > MAX_FORWARD_TO:
            raise ValueError(f"M365_DESK_FORWARD_TO: at most {MAX_FORWARD_TO} addresses")
        for address in self.forward_to:
            if not MAILBOX.match(address):
                raise ValueError(f"M365_DESK_FORWARD_TO: {address!r} is not an e-mail address")
        if self.filing_drive_id is not None and not DRIVE_ID.match(self.filing_drive_id):
            raise ValueError("M365_DESK_FILING_DRIVE_ID must be a document library's drive id (b!…)")
        if not FOLDER.match(self.filing_root):
            raise ValueError("M365_DESK_FILING_ROOT: a folder path, segments of letters, digits, spaces and . _ - ( )")
        if self.scene not in FAKE_SCENES:
            raise ValueError(f"M365_DESK_FAKE_SCENE is one of {', '.join(FAKE_SCENES)}")
        return self

    @property
    def bot_id(self) -> str:
        """The bot's Microsoft App ID (the application's, unless configured apart)."""
        return self.bot_app_id or self.client_id

    @property
    def bot_token_tenant(self) -> str:
        """The tenant the bot's Bot Connector token comes from: `bot_tenant_id`, else `tenant_id`."""
        return self.bot_tenant_id or self.tenant_id

    def channel(self, channel_id: str) -> Channel | None:
        return next((c for c in self.teams if c.channel_id == channel_id), None)

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake tenant in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only M365_DESK_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs "
            "without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        port = int(source.get("PORT", "8080"))
        token = _first(source, TOKEN_ENVS)
        server_token = SecretStr(token) if token else None
        insecure_dev = _first(source, INSECURE_DEV_ENVS) == "1"
        if source.get("M365_DESK_FAKE", "") in ("1", "true", "yes"):
            # The fake tenant only: nothing of a real configuration is read, so none can leak into it.
            return cls(
                tenant_id=FAKE_TENANT_ID,
                client_id=FAKE_CLIENT_ID,
                client_secret=SecretStr(FAKE_CLIENT_SECRET),
                mailbox=FAKE_MAILBOX,
                teams=(Channel(team_id=FAKE_TEAM_ID, channel_id=FAKE_CHANNEL_ID),),
                categories=FAKE_CATEGORIES,
                forward_to=FAKE_FORWARD_TO,
                filing_drive_id=FAKE_FILING_DRIVE_ID,
                scene=source.get("M365_DESK_FAKE_SCENE") or "default",
                fake=True,
                port=port,
                server_token=server_token,
                insecure_dev=insecure_dev,
            )
        return cls(
            tenant_id=source.get("M365_DESK_TENANT_ID", ""),
            client_id=source.get("M365_DESK_CLIENT_ID", ""),
            client_secret=SecretStr(source.get("M365_DESK_CLIENT_SECRET", "")),
            mailbox=source.get("M365_DESK_MAILBOX") or None,
            teams=_channels(source.get("M365_DESK_TEAMS", "")),
            bot_app_id=source.get("M365_DESK_BOT_APP_ID") or None,
            bot_tenant_id=source.get("M365_DESK_BOT_TENANT_ID") or None,
            service_url=source.get("M365_DESK_SERVICE_URL") or SERVICE_URL_DEFAULT,
            start_label=source.get("M365_DESK_START_LABEL") or START_LABEL_DEFAULT,
            categories=_strings(source.get("M365_DESK_CATEGORIES", ""), "M365_DESK_CATEGORIES"),
            forward_to=tuple(
                address.lower() for address in _strings(source.get("M365_DESK_FORWARD_TO", ""), "M365_DESK_FORWARD_TO")
            ),
            filing_drive_id=source.get("M365_DESK_FILING_DRIVE_ID") or None,
            filing_root=(source.get("M365_DESK_FILING_ROOT") or FILING_ROOT_DEFAULT).strip("/"),
            port=port,
            server_token=server_token,
            insecure_dev=insecure_dev,
        )


def _strings(raw: str, variable: str) -> tuple[str, ...]:
    """A list field: the JSON list the platform renders an array to, or values joined with commas."""
    text = raw.strip()
    if not text:
        return ()
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except ValueError as error:
            raise ValueError(f"{variable} must be a JSON list of strings") from error
        if not isinstance(loaded, list) or not all(isinstance(item, str) for item in loaded):
            raise ValueError(f"{variable} must be a JSON list of strings")
        values = [item.strip() for item in loaded]
    else:
        values = [item.strip() for item in text.split(",")]
    return tuple(dict.fromkeys(v for v in values if v))


def _channels(raw: str) -> tuple[Channel, ...]:
    """`M365_DESK_TEAMS`: a JSON list of `{team_id, channel_id}` (the platform renders the field so)."""
    if not raw.strip():
        return ()
    try:
        loaded = json.loads(raw)
    except ValueError as error:
        raise ValueError("M365_DESK_TEAMS must be a JSON list of {team_id, channel_id}") from error
    if not isinstance(loaded, list) or not all(isinstance(item, dict) for item in loaded):
        raise ValueError("M365_DESK_TEAMS must be a JSON list of {team_id, channel_id}")
    return tuple(Channel(team_id=str(i.get("team_id", "")), channel_id=str(i.get("channel_id", ""))) for i in loaded)


def allowed_service_url(url: str) -> bool:
    """A Bot Connector URL the bot's token may be sent to: https, on an allowed host, no credentials."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and (parts.hostname or "") in SERVICE_HOSTS
        and parts.port is None
        and not parts.username
        and not parts.query
        and not parts.fragment
    )
