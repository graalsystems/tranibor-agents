# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server has no identity of its own: it reaches LinkedIn only with the token of the person it is called for, which
the platform sends in `X-Tranibor-User-Token` on each call (a `user_consent` connected account, the core's ADR 0135).
It holds no credential, no client secret and no storage; the connector's `user_consent` settings are the platform's,
which runs the consent, and the server never reads them.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses
to start without it, except on the fake network with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local
demo. `LINKEDIN_FAKE=1` replaces LinkedIn with a seeded in-memory network, so tests and demos need no account.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The API every call goes to. Fixed, not configurable: an administrator cannot point a person's token at another host.
API_URL = "https://api.linkedin.com"
#: Where LinkedIn has a file sent: `www.linkedin.com/dms-uploads` for the versioned API, `api.linkedin.com/mediaUpload`
#: for the share API. An address anywhere else is refused.
UPLOAD_HOSTS = frozenset({"api.linkedin.com", "www.linkedin.com"})
#: LinkedIn's versioned API (`LinkedIn-Version: YYYYMM`). LinkedIn supports a version for at least a year after it
#: ships; the connector's `api_version` moves it without a new image.
DEFAULT_API_VERSION = "202606"
DEFAULT_DAILY_POSTS = 10
_VERSION = re.compile(r"^20[0-9]{2}(0[1-9]|1[0-2])$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake network only.
    insecure_dev: bool = False
    api_version: str = DEFAULT_API_VERSION
    #: The most posts this server publishes in one UTC day, every author together; one beyond is `rate_limited` and
    #: not sent.
    daily_post_limit: int = DEFAULT_DAILY_POSTS
    instance: str = "linkedin"
    entity: str = ""

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake network in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "LINKEDIN_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        version = source.get("LINKEDIN_API_VERSION", "").strip() or DEFAULT_API_VERSION
        if not _VERSION.match(version):
            raise ValueError("LINKEDIN_API_VERSION is a LinkedIn API version, YYYYMM (for example 202606)")
        limit = source.get("LINKEDIN_DAILY_POST_LIMIT", "").strip()
        if limit and (not limit.isdigit() or not 1 <= int(limit) <= 100):
            raise ValueError("LINKEDIN_DAILY_POST_LIMIT is a whole number from 1 to 100")
        return cls(
            fake=source.get("LINKEDIN_FAKE", "") in ("1", "true", "yes"),
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            api_version=version,
            daily_post_limit=int(limit) if limit else DEFAULT_DAILY_POSTS,
            instance=source.get("LINKEDIN_INSTANCE", "").strip() or "linkedin",
            entity=source.get("LINKEDIN_ENTITY", "").strip(),
        )
