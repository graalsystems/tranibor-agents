# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` and its sealed `secret_fields`
(`servers/boondmanager-records.yaml`). Every call is signed with the calling member's own API user token, sent per
call and never configured here (core ADR 0278).

Nothing is writable by default: an administrator lists the record types to open (`BOOND_WRITABLE_RECORD_TYPES`) and
allows deletions separately (`BOOND_ALLOW_DELETE`).

`BOOND_FAKE=1` replaces BoondManager with a small in-memory one; only `fake.env` of the descriptor switches it on.
`TRANIBOR_SERVER_TOKEN` is the bearer token the platform presents on every call (ADR 0096); the server refuses to
start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. An older core sets
`CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (former name, ADR 0226).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, model_validator

from .registry import WRITABLE

TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")
#: What an operator's infrastructure allows for everything that reaches BoondManager is below 2,000 calls a day.
MAX_DAILY_CALL_LIMIT = 1999
DEFAULT_DAILY_CALL_LIMIT = 500


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    return next((source[name] for name in names if source.get(name)), "")


def _boolean(source: Mapping[str, str], name: str) -> bool:
    raw = (source.get(name) or "").strip().lower()
    if raw in ("", "false", "0", "no"):
        return False
    if raw in ("true", "1", "yes"):
        return True
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _integer(source: Mapping[str, str], name: str) -> int | None:
    raw = (source.get(name) or "").strip()
    try:
        return int(raw) if raw else None
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from None


def _types(raw: str) -> tuple[str, ...]:
    listed = tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    unknown = [name for name in listed if name not in WRITABLE]
    if unknown:
        raise ValueError(
            f"BOOND_WRITABLE_RECORD_TYPES: {', '.join(unknown)} cannot be opened to writing; "
            f"the types are {', '.join(WRITABLE)}"
        )
    return listed


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False
    base_url: str | None = None
    client_token: SecretStr | None = None
    client_key: SecretStr | None = None
    #: The record types that may be created and updated; empty, the server only reads.
    writable_record_types: tuple[str, ...] = ()
    #: Whether the records of those types may be deleted too.
    allow_delete: bool = False
    #: The most calls sent to BoondManager in one UTC day, and the part of them one person may spend, in percent.
    daily_call_limit: int = DEFAULT_DAILY_CALL_LIMIT
    daily_call_share_per_person: int | None = None
    #: Where the day's count survives a restart; without it a restart starts the count again.
    call_counter_path: str | None = None
    #: Check that a member's token is their own BoondManager account (core ADR 0339). On unless turned off.
    verify_member_identity: bool = True

    @model_validator(mode="after")
    def _a_configuration_this_version_serves(self) -> Settings:
        if self.fake:
            return self
        parts = urlsplit(self.base_url or "")
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("BOOND_BASE_URL must be an https URL, such as https://ui.boondmanager.com/api")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("BOOND_BASE_URL must hold no credential, query or fragment")
        for name, secret in (("BOOND_CLIENT_TOKEN", self.client_token), ("BOOND_CLIENT_KEY", self.client_key)):
            if secret is None or not secret.get_secret_value():
                raise ValueError(f"{name} is not set (the organisation's API access)")
        if not 1 <= self.daily_call_limit <= MAX_DAILY_CALL_LIMIT:
            raise ValueError(f"BOOND_DAILY_CALL_LIMIT must be between 1 and {MAX_DAILY_CALL_LIMIT}")
        if self.daily_call_share_per_person is not None and not 1 <= self.daily_call_share_per_person <= 100:
            raise ValueError("BOOND_DAILY_CALL_SHARE_PER_PERSON is a percentage, 1 to 100")
        return self

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError("TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env

        def secret(name: str) -> SecretStr | None:
            return SecretStr(source[name]) if source.get(name) else None

        raw_token = _first(source, TOKEN_ENVS)
        limit = _integer(source, "BOOND_DAILY_CALL_LIMIT")
        fake = source.get("BOOND_FAKE", "") in ("1", "true", "yes")
        return cls(
            fake=fake,
            port=_integer(source, "PORT") or 8080,
            server_token=SecretStr(raw_token) if raw_token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            base_url=(source.get("BOOND_BASE_URL") or "").rstrip("/") or None,
            client_token=secret("BOOND_CLIENT_TOKEN"),
            client_key=secret("BOOND_CLIENT_KEY"),
            writable_record_types=WRITABLE if fake else _types(source.get("BOOND_WRITABLE_RECORD_TYPES") or ""),
            allow_delete=fake or _boolean(source, "BOOND_ALLOW_DELETE"),
            daily_call_limit=DEFAULT_DAILY_CALL_LIMIT if limit is None else limit,
            daily_call_share_per_person=_integer(source, "BOOND_DAILY_CALL_SHARE_PER_PERSON"),
            call_counter_path=source.get("BOOND_CALL_COUNTER_PATH") or None,
            verify_member_identity=_boolean(source, "BOOND_VERIFY_MEMBER_IDENTITY")
            if source.get("BOOND_VERIFY_MEMBER_IDENTITY")
            else True,
        )
