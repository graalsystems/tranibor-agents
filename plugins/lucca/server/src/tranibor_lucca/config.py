# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

Lucca serves what the profile needs through two APIs, each with its own credential (developers.luccasoftware.com,
read on 2026-12-06):

- **the Lucca API** (`/lucca-api/…`, version `2024-11-01`): employees, their employments (contracts) and job
  positions, legal entities. OAuth 2.0 client credentials: a client application created in Lucca (Integration
  keys) with read scopes only, its token from `accounts.world.luccasoftware.com`, sent as `Authorization: Bearer`.
- **the legacy Absences API** (`/api/v3/leaves`): leaves, one record per half-day. Its only documented
  authentication is an API key, sent as `Authorization: lucca application=<key>`, whose role grants the read.

`LUCCA_URL` is the account's host (`https://<account>.ilucca.net`, a test or demo account, or a sandbox), checked
against the shapes Lucca documents: the credentials go to no other host.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094). The server refuses to start without it, except on the fake
with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. `LUCCA_FAKE=1` replaces Lucca with a seeded in-memory
account (`fake.py`), so tests, demos and evals need none.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")  # former name, read until 0.32.0 (ADR 0226)
INSECURE_DEV_ENVS = (
    "TRANIBOR_SERVER_INSECURE_DEV",
    "CHOREGOS_SERVER_INSECURE_DEV",
)  # former name, read until 0.32.0 (ADR 0226)
INSTANCE_ENV = "TRANIBOR_INSTANCE_NAME"

#: Lucca's one token endpoint, for every account.
TOKEN_URL = "https://accounts.world.luccasoftware.com/connect/token"  # noqa: S105 - an endpoint, not a secret
API_VERSION = "2024-11-01"
#: The read scopes the client application holds, and no other.
SCOPES = (
    "employees.readonly",
    "employments.readonly",
    "job-positions.readonly",
    "departments.readonly",
    "legal-entities.readonly",
)
#: An account's host as Lucca documents it: production, test or demo, in the `net` or Swiss `ch` region, or a sandbox.
ACCOUNT_URL = re.compile(
    r"^https://[a-z0-9][a-z0-9-]{0,62}\.(?:(?:ilucca|ilucca-test|ilucca-demo)\.(?:net|ch)"
    r"|sandbox\.(?:eu1|eu2|ch1)\.luccasoftware\.com)$"
)
FAKE_URL = "https://boreal-conseil.ilucca-demo.net"
LEAVE_KINDS = frozenset({"paid_leave", "reduced_hours", "sick_leave", "unpaid_leave", "parental_leave", "other"})
_ENTITY_ID = re.compile(r"^[0-9A-Za-z_-]{1,40}$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    instance: str = "lucca"
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False
    url: str = ""
    token_url: str = TOKEN_URL
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    api_key: SecretStr = SecretStr("")
    #: The legal entities this instance serves (their Lucca API ids); empty: every entity the credentials reach.
    entities: tuple[str, ...] = ()
    #: A leave account's name → the profile's kind, for the names the built-in rules would read wrong.
    leave_kinds: dict[str, str] = {}

    def require_server_token(self) -> SecretStr | None:
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only LUCCA_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 "
            "runs without it)"
        )

    def require_account(self) -> None:
        if not ACCOUNT_URL.match(self.url):
            raise ValueError(
                "LUCCA_URL must be the account's address, https://<account>.ilucca.net (or ilucca-test, ilucca-demo, "
                ".ch, or a sandbox), with no path"
            )
        if self.token_url != TOKEN_URL:
            raise ValueError(f"LUCCA_TOKEN_URL is Lucca's token endpoint, {TOKEN_URL}")
        if not self.client_id or not self.client_secret.get_secret_value():
            raise ValueError(
                "LUCCA_CLIENT_ID and LUCCA_CLIENT_SECRET are required (the Lucca API's client application)"
            )
        if not self.api_key.get_secret_value():
            raise ValueError("LUCCA_API_KEY is required (the legacy Absences API's key, for the leaves)")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        fake = source.get("LUCCA_FAKE", "") in ("1", "true", "yes")
        common = {
            "instance": source.get(INSTANCE_ENV, "") or "lucca",
            "port": int(source.get("PORT", "8080")),
            "server_token": SecretStr(token) if token else None,
            "insecure_dev": _first(source, INSECURE_DEV_ENVS) == "1",
        }
        if fake:
            # The fake account only: nothing of a real configuration is read, so none can leak into it.
            return cls(
                fake=True,
                url=FAKE_URL,
                client_id="fake-client",
                client_secret=SecretStr("fake-client-secret"),
                api_key=SecretStr("fake-api-key"),
                **common,
            )
        return cls(
            url=source.get("LUCCA_URL", "").strip().rstrip("/"),
            token_url=source.get("LUCCA_TOKEN_URL", "") or TOKEN_URL,
            client_id=source.get("LUCCA_CLIENT_ID", ""),
            client_secret=SecretStr(source.get("LUCCA_CLIENT_SECRET", "")),
            api_key=SecretStr(source.get("LUCCA_API_KEY", "")),
            entities=_entities(source.get("LUCCA_ENTITIES", "")),
            leave_kinds=_leave_kinds(source.get("LUCCA_LEAVE_KINDS", "")),
            **common,
        )


def _entities(raw: str) -> tuple[str, ...]:
    """`LUCCA_ENTITIES`: a JSON list (the platform renders an array so) or ids joined with commas."""
    text = raw.strip()
    if not text:
        return ()
    values = json.loads(text) if text.startswith("[") else text.split(",")
    if not isinstance(values, list):
        raise ValueError("LUCCA_ENTITIES is a list of legal entity ids")
    ids = tuple(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
    if not all(_ENTITY_ID.match(i) for i in ids):
        raise ValueError("LUCCA_ENTITIES is a list of legal entity ids (letters, digits, - and _)")
    return ids


def _leave_kinds(raw: str) -> dict[str, str]:
    """`LUCCA_LEAVE_KINDS`: a JSON object, a leave account's name → one of the profile's kinds."""
    if not raw.strip():
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError as error:
        raise ValueError("LUCCA_LEAVE_KINDS is a JSON object, account name → kind") from error
    if not isinstance(loaded, dict) or not all(isinstance(k, str) and v in LEAVE_KINDS for k, v in loaded.items()):
        raise ValueError(f"LUCCA_LEAVE_KINDS maps account names to one of {', '.join(sorted(LEAVE_KINDS))}")
    return {k.strip().casefold(): str(v) for k, v in loaded.items()}
