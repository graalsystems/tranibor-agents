# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The only setting is the Confluence Cloud site (`DOCUMENTS_CONFLUENCE_BASE_URL`, the connector's `base_url`:
`https://<site>.atlassian.net/wiki`). It is also where the platform opens the network (the descriptor's
`egress.from_fields`) and the only host the person's credentials are ever sent to: the server accepts an
`atlassian.net` address and nothing else, so no configuration can point them elsewhere.

The server holds no credential of its own and no storage: the person's email and API token come with each call
(`member.py`), and nothing is indexed, cached or kept between calls.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server
refuses to start without it, except on the fake site with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a
local demo. `DOCUMENTS_CONFLUENCE_FAKE=1` replaces Confluence with a seeded in-memory site, so tests and demos need
no account.

The core names the pod's variable `TRANIBOR_SERVER_TOKEN` since its `TRANIBOR_*` rename (core ADR 0176,
S75-04); an older core sets `CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (and
`CHOREGOS_SERVER_INSECURE_DEV` likewise).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")
BASE_URL_ENV = "DOCUMENTS_CONFLUENCE_BASE_URL"
#: The site the platform runs the server on when it runs it on its fake.
FAKE_BASE_URL = "https://example.atlassian.net/wiki"
_SITE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def site_url(value: str) -> str:
    """`https://<site>.atlassian.net/wiki` from the connector's `base_url` (the `/wiki` part is optional);
    `ValueError` for anything else: another scheme, host or domain, a login, a port, a path, a query."""
    parts = urlsplit(value.strip())
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or parts.path not in ("", "/", "/wiki", "/wiki/")
        or parts.query
        or parts.fragment
        or not _SITE.fullmatch(host)
    ):
        raise ValueError(f"{value!r} is not the address of a Confluence Cloud site (https://<site>.atlassian.net/wiki)")
    return f"https://{host}/wiki"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: `https://<site>.atlassian.net/wiki`; empty until configured (the server then refuses to start).
    base_url: str = ""
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake site only.
    insecure_dev: bool = False

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake site in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only DOCUMENTS_CONFLUENCE_FAKE=1 with "
            "TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    def require_base_url(self) -> str:
        if not self.base_url:
            raise ValueError(f"{BASE_URL_ENV} is not set: the connector's `base_url` is the Confluence Cloud site")
        return self.base_url

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        fake = source.get("DOCUMENTS_CONFLUENCE_FAKE", "") in ("1", "true", "yes")
        given = source.get(BASE_URL_ENV, "").strip()
        return cls(
            fake=fake,
            port=int(source.get("PORT", "8080")),
            base_url=site_url(given) if given else (FAKE_BASE_URL if fake else ""),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
        )
