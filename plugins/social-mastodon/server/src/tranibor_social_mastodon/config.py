# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server has no identity of its own. Each member types, in My account, an access token of their Mastodon account
(`member_secret_fields`, the core's ADR 0278); the platform sends it on a call made for that member, in
`X-Tranibor-Member-Secret-access-token`, and nowhere else. The organisation configures only the instance the accounts
live on (`instance_url`), which is also the only host the server may reach.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses
to start without it, except on the fake network with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local
demo. `MASTODON_FAKE=1` replaces Mastodon with a seeded in-memory instance, so tests and demos need no account.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The fake instance's address, used when `MASTODON_FAKE=1` and no instance is configured.
FAKE_INSTANCE = "https://social.boreal.example"
DEFAULT_DAILY_POSTS = 10


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def instance_origin(url: str) -> str:
    """`https://host[:port]`, nothing else: no path, no query, no user-info. Refused otherwise."""
    parts = urlsplit(url.strip())
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("MASTODON_INSTANCE_URL is an https origin, for example https://mastodon.social")
    port = f":{parts.port}" if parts.port else ""
    return f"https://{parts.hostname.lower()}{port}"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake network only.
    insecure_dev: bool = False
    instance_url: str = FAKE_INSTANCE
    #: The most posts this server publishes in one UTC day, every member together; one beyond is `rate_limited` and
    #: not sent.
    daily_post_limit: int = DEFAULT_DAILY_POSTS
    instance: str = "mastodon"
    entity: str = ""

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake network in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "MASTODON_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        limit = source.get("MASTODON_DAILY_POST_LIMIT", "").strip()
        if limit and (not limit.isdigit() or not 1 <= int(limit) <= 100):
            raise ValueError("MASTODON_DAILY_POST_LIMIT is a whole number from 1 to 100")
        fake = source.get("MASTODON_FAKE", "") in ("1", "true", "yes")
        url = source.get("MASTODON_INSTANCE_URL", "").strip()
        if not url and not fake:
            raise ValueError("MASTODON_INSTANCE_URL is required: the instance the members' accounts live on")
        return cls(
            fake=fake,
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            instance_url=instance_origin(url or FAKE_INSTANCE),
            daily_post_limit=int(limit) if limit else DEFAULT_DAILY_POSTS,
            instance=source.get("MASTODON_INSTANCE", "").strip() or "mastodon",
            entity=source.get("MASTODON_ENTITY", "").strip(),
        )
