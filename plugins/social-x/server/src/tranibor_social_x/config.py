# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server has no identity of its own: it reaches X only with the token of the person it is called for, which the
platform sends in `X-Tranibor-User-Token` on each call (a `user_consent` connected account, the core's ADR 0135). It
holds no credential and no storage; the connector's `user_consent` settings are the platform's, which runs the
consent, and the server never reads them.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses
to start without it, except on the fake network with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local
demo. `X_FAKE=1` replaces X with a seeded in-memory network, so tests and demos need no account.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The only host the server calls. Fixed, not configurable: an administrator cannot point a person's token at another
#: host.
API_URL = "https://api.x.com"
DEFAULT_DAILY_POSTS = 10
#: The weighted length X takes from every account, and the longest it takes from a Premium one.
STANDARD_LENGTH = 280
LONGEST = 25_000


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def _whole(source: Mapping[str, str], name: str, low: int, high: int, default: int) -> int:
    value = source.get(name, "").strip()
    if not value:
        return default
    if not (value.isascii() and value.isdigit()) or not low <= int(value) <= high:
        raise ValueError(f"{name} is a whole number from {low} to {high}")
    return int(value)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake network only.
    insecure_dev: bool = False
    #: The longest post, in X's weighted characters; one beyond is `refused: too_long` and not sent.
    max_length: int = STANDARD_LENGTH
    #: The most posts this server publishes in one UTC day, every author together; one beyond is `rate_limited` and
    #: not sent.
    daily_post_limit: int = DEFAULT_DAILY_POSTS
    instance: str = "x"
    entity: str = ""

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake network in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "X_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        return cls(
            fake=source.get("X_FAKE", "") in ("1", "true", "yes"),
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            max_length=_whole(source, "X_MAX_LENGTH", STANDARD_LENGTH, LONGEST, STANDARD_LENGTH),
            daily_post_limit=_whole(source, "X_DAILY_POST_LIMIT", 1, 100, DEFAULT_DAILY_POSTS),
            instance=source.get("X_INSTANCE", "").strip() or "x",
            entity=source.get("X_ENTITY", "").strip(),
        )
