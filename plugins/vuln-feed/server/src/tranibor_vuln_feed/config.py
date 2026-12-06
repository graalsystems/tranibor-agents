# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` and its sealed `secret_fields`
(`servers/vuln-feed.yaml`). `VULN_FEED_FAKE=1` serves a seeded feed through the same code (an
`httpx.MockTransport` on the configured URL, or on `FAKE_FEED_URL`), so tests and demos need no detector.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server
refuses to start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a
local demo. An older core sets `CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (and
`CHOREGOS_SERVER_INSECURE_DEV` likewise): former name, read until 0.32.0 (ADR 0226).
"""

from __future__ import annotations

import os
import ssl
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr, model_validator

#: Where the fake feed answers when no URL is configured (example.com: never a real detector).
FAKE_FEED_URL = "https://feed.example.com/feed/vulnerability"
FAKE_ENV = "VULN_FEED_FAKE"
#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")
#: Set by whoever installs the server (or the platform, when it does): how this instance names itself.
INSTANCE_ENV = "TRANIBOR_INSTANCE_NAME"
DEFAULT_INSTANCE = "vuln-feed"
DEFAULT_MAX_AGE_HOURS = 48
MAX_AGE_HOURS_LIMIT = 24 * 365
DEFAULT_TIMEOUT_S = 20
#: The platform cuts a plugin call at 30 s: a fetch must give up before, with room to answer.
TIMEOUT_S_LIMIT = 25


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def _integer(source: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = source.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}, not {raw!r}")
    return int(raw)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    #: The feed's URL (`vulnerability-feed/1`), HTTPS only.
    feed_url: str
    #: Sent as `Authorization: Bearer <token>` when set; never logged.
    token: SecretStr | None = None
    #: PEM text of the CA that signed the feed's certificate, when it is a private one.
    ca_cert: str | None = None
    #: A feed observed longer ago than this is stale: still listed, named in `unavailable`, never a measure.
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS
    #: How long one fetch may take, connection included.
    timeout_s: int = DEFAULT_TIMEOUT_S
    fake: bool = False
    #: The name of this instance of the server: its connector's name in the platform (`get_provider` says it).
    instance: str = DEFAULT_INSTANCE
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake only.
    insecure_dev: bool = False

    @model_validator(mode="after")
    def _valid(self) -> Settings:
        if not self.feed_url.startswith("https://"):
            raise ValueError("VULN_FEED_URL must be an https:// URL")
        if not 1 <= self.max_age_hours <= MAX_AGE_HOURS_LIMIT:
            raise ValueError(f"VULN_FEED_MAX_AGE_HOURS must be from 1 to {MAX_AGE_HOURS_LIMIT}")
        if not 1 <= self.timeout_s <= TIMEOUT_S_LIMIT:
            raise ValueError(f"VULN_FEED_TIMEOUT_S must be from 1 to {TIMEOUT_S_LIMIT}")
        if self.ca_cert is not None:
            if "BEGIN CERTIFICATE" not in self.ca_cert:
                raise ValueError("VULN_FEED_CA_CERT must be PEM text (-----BEGIN CERTIFICATE-----)")
            try:
                ssl.create_default_context(cadata=self.ca_cert)
            except (ssl.SSLError, ValueError) as error:
                raise ValueError(f"VULN_FEED_CA_CERT is not a certificate this server can read ({error})") from error
        return self

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses to "
            "start without the platform's token (only VULN_FEED_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs "
            "without it)"
        )

    def verify(self) -> ssl.SSLContext | bool:
        """What the HTTP client checks the feed's certificate against: the private CA when one is given."""
        return ssl.create_default_context(cadata=self.ca_cert) if self.ca_cert else True

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        feed_token = source.get("VULN_FEED_TOKEN", "").strip()
        fake = source.get(FAKE_ENV, "") in ("1", "true", "yes")
        return cls(
            # The fake needs nothing of the configuration (that is how the platform starts it), and honours what
            # is given (a test's URL, maximum age or feed token).
            feed_url=source.get("VULN_FEED_URL", "").strip() or (FAKE_FEED_URL if fake else ""),
            token=SecretStr(feed_token) if feed_token else None,
            ca_cert=source.get("VULN_FEED_CA_CERT", "").strip() or None,
            max_age_hours=_integer(source, "VULN_FEED_MAX_AGE_HOURS", DEFAULT_MAX_AGE_HOURS, 1, MAX_AGE_HOURS_LIMIT),
            timeout_s=_integer(source, "VULN_FEED_TIMEOUT_S", DEFAULT_TIMEOUT_S, 1, TIMEOUT_S_LIMIT),
            fake=fake,
            instance=source.get(INSTANCE_ENV, "") or DEFAULT_INSTANCE,
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
        )
