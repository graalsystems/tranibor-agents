# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server has no identity of its own on Instagram. Each member types, in My account, the access token of the
professional account they look after (`member_secret_fields`, the core's ADR 0278); the platform sends it on a call
made for that member, in `X-Tranibor-Member-Secret-access-token`, and nowhere else.

The organisation configures a bucket of an S3-compatible store (`media_*`), because Instagram takes no file: it reads
each one at a public address. The server puts a file there for the time of a publication, gives Instagram a signed
address that ends by itself, and deletes the file. The bucket itself stays private.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses
to start without it, except on the fake network with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local
demo. `INSTAGRAM_FAKE=1` replaces Instagram and the store with in-memory ones, so tests and demos need no account.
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

#: The API every call goes to. Fixed, not configurable: an administrator cannot point a member's token at another host.
API_URL = "https://graph.instagram.com"
DEFAULT_API_VERSION = "v27.0"
DEFAULT_REGION = "us-east-1"
DEFAULT_DAILY_POSTS = 10
FAKE_STORE = {
    "INSTAGRAM_MEDIA_ENDPOINT": "https://objects.boreal.example",
    "INSTAGRAM_MEDIA_BUCKET": "instagram-media",
    "INSTAGRAM_MEDIA_ACCESS_KEY": "fake-access-key",
    "INSTAGRAM_MEDIA_SECRET_KEY": "fake-secret-key",
}
_VERSION = re.compile(r"^v[0-9]{2}\.[0-9]$")
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_REGION = re.compile(r"^[a-z0-9-]{1,40}$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def endpoint_origin(url: str) -> str:
    """`https://host[:port]`, nothing else: no path, no query, no user-info. Refused otherwise."""
    parts = urlsplit(url.strip())
    beyond = parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment
    if parts.scheme != "https" or not parts.hostname or beyond:
        raise ValueError("INSTAGRAM_MEDIA_ENDPOINT is an https origin, for example https://s3.eu-west-3.amazonaws.com")
    return f"https://{parts.hostname.lower()}{f':{parts.port}' if parts.port else ''}"


class Store(BaseModel):
    """The bucket a publication's files wait in while Instagram reads them."""

    model_config = ConfigDict(frozen=True)

    endpoint: str
    bucket: str
    region: str = DEFAULT_REGION
    access_key: str
    secret_key: SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake network only.
    insecure_dev: bool = False
    api_version: str = DEFAULT_API_VERSION
    store: Store
    #: The most posts this server publishes in one UTC day, every account together; one beyond is `rate_limited` and
    #: not sent.
    daily_post_limit: int = DEFAULT_DAILY_POSTS
    instance: str = "instagram"
    entity: str = ""

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake network in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "INSTAGRAM_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = dict(os.environ if env is None else env)
        fake = source.get("INSTAGRAM_FAKE", "") in ("1", "true", "yes")
        if fake:
            source = FAKE_STORE | {name: value for name, value in source.items() if value}
        limit = source.get("INSTAGRAM_DAILY_POST_LIMIT", "").strip()
        if limit and (not limit.isdigit() or not 1 <= int(limit) <= 100):
            raise ValueError("INSTAGRAM_DAILY_POST_LIMIT is a whole number from 1 to 100")
        version = source.get("INSTAGRAM_API_VERSION", "").strip() or DEFAULT_API_VERSION
        if not _VERSION.match(version):
            raise ValueError("INSTAGRAM_API_VERSION is a version of Meta's Graph API, for example v27.0")
        token = _first(source, TOKEN_ENVS)
        return cls(
            fake=fake,
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            api_version=version,
            store=_store(source),
            daily_post_limit=int(limit) if limit else DEFAULT_DAILY_POSTS,
            instance=source.get("INSTAGRAM_INSTANCE", "").strip() or "instagram",
            entity=source.get("INSTAGRAM_ENTITY", "").strip(),
        )


def _store(source: Mapping[str, str]) -> Store:
    values = {name: source.get(name, "").strip() for name in FAKE_STORE}
    missing = sorted(name for name, value in values.items() if not value)
    if missing:
        raise ValueError(f"{missing[0]} is required: Instagram reads a post's files from a store")
    bucket = values["INSTAGRAM_MEDIA_BUCKET"]
    region = source.get("INSTAGRAM_MEDIA_REGION", "").strip() or DEFAULT_REGION
    if not _BUCKET.match(bucket) or not _REGION.match(region):
        raise ValueError("INSTAGRAM_MEDIA_BUCKET and INSTAGRAM_MEDIA_REGION are an S3 bucket's name and region")
    return Store(
        endpoint=endpoint_origin(values["INSTAGRAM_MEDIA_ENDPOINT"]),
        bucket=bucket,
        region=region,
        access_key=values["INSTAGRAM_MEDIA_ACCESS_KEY"],
        secret_key=SecretStr(values["INSTAGRAM_MEDIA_SECRET_KEY"]),
    )
