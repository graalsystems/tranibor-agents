# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server has no configuration of its own and no identity of its own: it reaches Microsoft Graph only
with the token of the person it is called for, which the platform sends in `X-Tranibor-User-Token` on each
call (a `user_consent` connected account, the core's ADR 0135). It holds no credential, no client secret and
no storage: nothing is indexed, cached or kept between calls.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The
server refuses to start without it, except on the fake tenant with `TRANIBOR_SERVER_INSECURE_DEV=1` said
explicitly, for a local demo. `DOCUMENTS_SHAREPOINT_FAKE=1` replaces Microsoft Graph with a seeded in-memory
tenant, so tests and demos need no account.

The only configuration the server reads are the tenant's own SharePoint and OneDrive hosts, optional, which are
where Graph redirects a file's download to (`DOCUMENTS_SHAREPOINT_SHAREPOINT_URL`,
`DOCUMENTS_SHAREPOINT_ONEDRIVE_URL`, each `https://<host>`). The platform opens the network to them (the
descriptor's `egress.from_fields`); the server downloads from nothing else, and without one it reads Excel
workbooks only.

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


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


#: The only Graph the server calls. Fixed, not configurable: an administrator cannot point the person's
#: token at another host.
GRAPH_URL = "https://graph.microsoft.com/v1.0"


#: Where a file's download is when the platform runs the server on its fake: the fake tenant's own hosts.
FAKE_DOWNLOAD_HOSTS = frozenset({"example.sharepoint.test", "example-my.sharepoint.test"})
#: The two settings that name the tenant's hosts: SharePoint's (`<tenant>.sharepoint.com`) and OneDrive's
#: (`<tenant>-my.sharepoint.com`).
DOWNLOAD_HOST_ENVS = ("DOCUMENTS_SHAREPOINT_SHAREPOINT_URL", "DOCUMENTS_SHAREPOINT_ONEDRIVE_URL")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def host_of(url: str) -> str:
    """The host of an `https://<host>` setting, lower case; `ValueError` for anything else (a scheme but https, a
    login, a port, a path, an address that is not a DNS name): such a value never becomes a host a download
    may be fetched from."""
    parts = urlsplit(url.strip())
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
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not _HOST.fullmatch(host)
        or host.rsplit(".", 1)[-1].isdigit()  # an IPv4 address is not a name: the tenant's hosts are
    ):
        raise ValueError(f"{url!r} is not an https://<host> address")
    return host


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake tenant only.
    insecure_dev: bool = False
    #: The hosts a file's download may come from (lower case, exact match): the tenant's SharePoint and OneDrive hosts
    #: as the administrator set them. Empty: Excel workbooks only, nothing is ever downloaded.
    download_hosts: frozenset[str] = frozenset()

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake tenant in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only DOCUMENTS_SHAREPOINT_FAKE=1 with "
            "TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        fake = source.get("DOCUMENTS_SHAREPOINT_FAKE", "") in ("1", "true", "yes")
        hosts = frozenset(host_of(source[name]) for name in DOWNLOAD_HOST_ENVS if source.get(name, "").strip())
        return cls(
            fake=fake,
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            download_hosts=hosts or (FAKE_DOWNLOAD_HOSTS if fake else frozenset()),
        )
