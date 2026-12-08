# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

`LUCCA_API_KEY` is an API key of the Lucca account (sent as `Authorization: lucca application=<key>`), sealed by the
platform. `LUCCA_BASE_URL` is the account's own address (`https://<account>.ilucca.net`): it is the one host the server
may reach, and it is checked here so that a key cannot be pointed at another site. `LUCCA_FAKE=1` replaces Lucca with a
seeded in-memory company: no account needed.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses to
start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. An older core sets
`CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (and `CHOREGOS_SERVER_INSECURE_DEV` likewise).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

DEFAULT_INSTANCE = "lucca"
FAKE_BASE_URL = "https://boreal.ilucca.net"
#: Pages of 1000 a scan may read before the answer is refused as too large (60 000 rows).
DEFAULT_MAX_SCAN_PAGES = 60

#: An account's address: its name, then one of Lucca's two documented hosts (`ilucca.net`, and the sandbox's
#: `ilucca-test.net`, which the vendor's pages name by the pattern only: see the procedure).
BASE_URL = re.compile(r"^https://([a-z0-9][a-z0-9-]*)\.(ilucca\.net|ilucca-test\.net)/?$")

LEAVE_KINDS = ("paid_leave", "unpaid_leave", "sick", "time_off_in_lieu", "parental", "other")
PAY_KINDS = ("absence", "bonus", "allowance", "flat_fee", "bonus_advance", "overtime", "other")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def _kinds(env: Mapping[str, str], name: str, allowed: tuple[str, ...]) -> dict[str, str]:
    """`{"<id>": "<kind>"}` from a JSON object; an id is a number, a kind is one of the profile's."""
    raw = env.get(name, "").strip()
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"{name} is not JSON") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f'{name} is a JSON object such as {{"12": "{allowed[0]}"}}')
    for ident, kind in loaded.items():
        if not str(ident).isdigit() or kind not in allowed:
            raise ValueError(f"{name}: `{ident}` must be a number and its kind one of {', '.join(allowed)}")
    return {str(k): str(v) for k, v in loaded.items()}


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake only.
    insecure_dev: bool = False
    #: The Lucca API key; absent on the fake.
    api_key: SecretStr | None = None
    base_url: str = FAKE_BASE_URL
    #: What `get_provider` calls this instance (the connector's name).
    instance: str = DEFAULT_INSTANCE
    max_scan_pages: int = DEFAULT_MAX_SCAN_PAGES
    #: Lucca's leave account id -> the profile's absence kind; an account not listed is `other`.
    leave_kinds: dict[str, str] = {}
    #: Lucca's variable nature id -> the profile's pay-variable kind; a nature not listed is `bonus` when its
    #: category code is BONUS, else `other`.
    pay_kinds: dict[str, str] = {}

    @property
    def tenant(self) -> str:
        found = BASE_URL.match(self.base_url)
        return found.group(1) if found else "lucca"

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only LUCCA_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 "
            "runs without it)"
        )

    def require_api_key(self) -> SecretStr:
        if self.api_key is None or not self.api_key.get_secret_value():
            raise ValueError("LUCCA_API_KEY is not set: the server has no credential to read Lucca with")
        return self.api_key

    @staticmethod
    def from_env(env: Mapping[str, str]) -> Settings:
        fake = env.get("LUCCA_FAKE", "") == "1"
        token = _first(env, TOKEN_ENVS)
        key = env.get("LUCCA_API_KEY", "").strip()
        base = env.get("LUCCA_BASE_URL", "").strip() or (FAKE_BASE_URL if fake else "")
        try:
            pages = int(env.get("LUCCA_MAX_SCAN_PAGES", "") or DEFAULT_MAX_SCAN_PAGES)
        except ValueError as exc:
            raise ValueError("LUCCA_MAX_SCAN_PAGES is not a number") from exc
        if not 1 <= pages <= 500:
            raise ValueError("LUCCA_MAX_SCAN_PAGES is between 1 and 500")
        if not fake and not key:
            raise ValueError("LUCCA_API_KEY is not set: the server has no credential to read Lucca with")
        if not BASE_URL.match(base):
            raise ValueError("LUCCA_BASE_URL is the account's address, https://<account>.ilucca.net")
        return Settings(
            fake=fake,
            port=int(env.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(env, INSECURE_DEV_ENVS) == "1",
            api_key=SecretStr(key) if key else None,
            base_url=base.rstrip("/"),
            instance=env.get("LUCCA_INSTANCE", "").strip() or DEFAULT_INSTANCE,
            max_scan_pages=pages,
            leave_kinds=_kinds(env, "LUCCA_LEAVE_KINDS", LEAVE_KINDS),
            pay_kinds=_kinds(env, "LUCCA_PAY_KINDS", PAY_KINDS),
        )
