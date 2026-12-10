# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` and its sealed `secret_fields`
(`servers/boondmanager.yaml`). `BOOND_FAKE=1` replaces BoondManager with a seeded in-memory one
(`BOOND_FAKE_SCENE` picks its data), so tests and demos need no account. The fake is never a configuration
value: only `fake.env` of the descriptor switches it on.

Two things are configured apart:

- **how the server reads** (`BOOND_READ_ENGINE`): `api` (BoondManager's REST API) or `postgres` (a mirror
  with the documented schema, `PROFILE.md`, "The postgres engine"). A reading engine never writes.
- **how it writes**: always the REST API, as a dedicated API user (`BOOND_BASE_URL`, `BOOND_USER_TOKEN`,
  `BOOND_CLIENT_TOKEN`, `BOOND_CLIENT_KEY`), with `BOOND_DAILY_CALL_LIMIT` as a ceiling on every call this server
  sends to BoondManager in one UTC day (reads of the `api` engine and writes alike).

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0096): the bearer token it presents on every call. The server
refuses to start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. The core
names the variable `TRANIBOR_SERVER_TOKEN` since its rename; an older core sets `CHOREGOS_SERVER_TOKEN`, still
read when the new name is absent (former name, read until 0.32.0, ADR 0226).
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, model_validator

from .engines.fake import scene_name
from .hr import PAY_KINDS, normalise_name

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

READ_ENGINES = ("api", "postgres")

#: BoondManager's own ceiling for this deployment's infrastructure is 2,000 calls a day: the limit is refused
#: at or above it, so a misconfigured value cannot spend the whole line.
MAX_DAILY_CALL_LIMIT = 1999
DEFAULT_DAILY_CALL_LIMIT = 1000


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


def _states(raw: str, name: str) -> tuple[int, ...]:
    try:
        return tuple(sorted({int(part) for part in raw.replace(" ", "").split(",") if part}))
    except ValueError as error:
        raise ValueError(f"{name} must be a comma-separated list of integers, got {raw!r}") from error


def _pay_kinds(raw: str) -> dict[str, str]:
    """`BOOND_PAY_KINDS`: a JSON object, the name of an advantage type to the profile's kind of pay variable."""
    if not raw.strip():
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        raise ValueError('BOOND_PAY_KINDS must be a JSON object such as {"Prime exceptionnelle": "bonus"}') from None
    if not isinstance(loaded, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in loaded.items()):
        raise ValueError("BOOND_PAY_KINDS must be a JSON object of text to text")
    bad = sorted({v for v in loaded.values() if v not in PAY_KINDS})
    if bad:
        raise ValueError(f"BOOND_PAY_KINDS: {', '.join(bad)} is not a kind of pay variable ({', '.join(PAY_KINDS)})")
    return {normalise_name(k): v for k, v in loaded.items()}


def _integer(source: Mapping[str, str], name: str, default: int) -> int:
    raw = source.get(name) or ""
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from None


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    scene: str = "default"
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False

    #: `api` or `postgres`; `None` on the fake.
    read_engine: str | None = None
    #: BoondManager's REST API (`https://<host>/api`): writes, and reads of the `api` engine.
    base_url: str | None = None
    user_token: SecretStr | None = None
    client_token: SecretStr | None = None
    client_key: SecretStr | None = None
    #: The resource id of the dedicated API user: the `expectedValidator` of every validation, rejection or
    #: reopening BoondManager is asked for (it must be a validator allowed on the report).
    validator_resource_id: int | None = None
    #: Ceiling on the calls this server sends to BoondManager in one UTC day.
    daily_call_limit: int = DEFAULT_DAILY_CALL_LIMIT
    #: Where the day's count survives a restart (optional; without it a restart starts the day's count again).
    call_counter_path: str | None = None
    #: The mirror (engine `postgres`). `postgres_url` is the mirror's address written as an http URL with its port
    #: (`http://mirror.internal:5432`): the platform derives a server's network rules from URL-shaped fields, so
    #: only its host and port are used, and the connection is PostgreSQL.
    postgres_url: str | None = None
    postgres_database: str | None = None
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None
    postgres_schema: str = "raw"
    #: The resource states that are `inactive` (BoondManager's state dictionary is tenant-specific).
    inactive_resource_states: tuple[int, ...] = (0, 5)
    #: The name this instance reports in `get_provider` (the platform's connector name is not visible here).
    instance: str = "boondmanager"
    entity: str | None = None
    #: The administrator's own map of an advantage type's name (casefolded) to a kind of pay variable; what it
    #: does not list is classified by `hr.classify`.
    pay_kinds: dict[str, str] = {}

    @model_validator(mode="after")
    def _a_configuration_this_version_serves(self) -> Settings:
        if self.fake:
            return self
        if self.read_engine not in READ_ENGINES:
            raise ValueError(f"BOOND_READ_ENGINE must be one of {', '.join(READ_ENGINES)}, got {self.read_engine!r}")
        self._api_connection()
        if self.validator_resource_id is None or self.validator_resource_id < 1:
            raise ValueError("BOOND_VALIDATOR_RESOURCE_ID is not set (the API user's resource id, a positive integer)")
        if not 1 <= self.daily_call_limit <= MAX_DAILY_CALL_LIMIT:
            raise ValueError(
                f"BOOND_DAILY_CALL_LIMIT must be between 1 and {MAX_DAILY_CALL_LIMIT} "
                "(the infrastructure allows fewer than 2,000 BoondManager calls a day)"
            )
        if self.read_engine == "postgres":
            parts = urlsplit(self.postgres_url or "")
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.port is None:
                raise ValueError(
                    "BOOND_POSTGRES_URL must be an http URL with a port, such as http://mirror.internal:5432"
                )
            for name, value in (
                ("BOOND_POSTGRES_DATABASE", self.postgres_database),
                ("BOOND_POSTGRES_USER", self.postgres_user),
            ):
                if not value:
                    raise ValueError(f"{name} is not set")
            if self.postgres_password is None or not self.postgres_password.get_secret_value():
                raise ValueError("BOOND_POSTGRES_PASSWORD is not set (the mirror's read-only user)")
            if not self.postgres_schema.isidentifier():
                raise ValueError("BOOND_POSTGRES_SCHEMA must be a plain identifier such as raw")
        return self

    @property
    def postgres_dsn(self) -> SecretStr | None:
        """The mirror's connection string, built from its parts (never logged)."""
        if not (self.postgres_url and self.postgres_database and self.postgres_user and self.postgres_password):
            return None
        parts = urlsplit(self.postgres_url)
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password.get_secret_value(), safe="")
        return SecretStr(
            f"postgresql://{user}:{password}@{parts.hostname}:{parts.port}/{quote(self.postgres_database, safe='')}"
        )

    def _api_connection(self) -> None:
        """Refuse an incomplete or unsafe connection before anything listens (the writes need it on both engines)."""
        parts = urlsplit(self.base_url or "")
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("BOOND_BASE_URL must be an https URL, such as https://ui.boondmanager.com/api")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("BOOND_BASE_URL must hold no credential, query or fragment")
        for name, secret in (
            ("BOOND_USER_TOKEN", self.user_token),
            ("BOOND_CLIENT_TOKEN", self.client_token),
            ("BOOND_CLIENT_KEY", self.client_key),
        ):
            if secret is None or not secret.get_secret_value():
                raise ValueError(f"{name} is not set (the dedicated API user's credentials)")

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only BOOND_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs "
            "without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        raw_token = _first(source, TOKEN_ENVS)
        common = {
            "port": _integer(source, "PORT", 8080),
            "server_token": SecretStr(raw_token) if raw_token else None,
            "insecure_dev": _first(source, INSECURE_DEV_ENVS) == "1",
            "instance": source.get("BOOND_INSTANCE") or "boondmanager",
            "entity": source.get("BOOND_ENTITY") or None,
            "pay_kinds": _pay_kinds(source.get("BOOND_PAY_KINDS") or ""),
        }
        if source.get("BOOND_FAKE", "") in ("1", "true", "yes"):
            return cls(fake=True, scene=scene_name(source.get("BOOND_FAKE_SCENE") or "default"), **common)

        def secret(name: str) -> SecretStr | None:
            return SecretStr(source[name]) if source.get(name) else None

        return cls(
            read_engine=source.get("BOOND_READ_ENGINE") or None,
            base_url=(source.get("BOOND_BASE_URL") or "").rstrip("/") or None,
            user_token=secret("BOOND_USER_TOKEN"),
            client_token=secret("BOOND_CLIENT_TOKEN"),
            client_key=secret("BOOND_CLIENT_KEY"),
            validator_resource_id=int(source["BOOND_VALIDATOR_RESOURCE_ID"])
            if (source.get("BOOND_VALIDATOR_RESOURCE_ID") or "").isdigit()
            else None,
            daily_call_limit=_integer(source, "BOOND_DAILY_CALL_LIMIT", DEFAULT_DAILY_CALL_LIMIT),
            call_counter_path=source.get("BOOND_CALL_COUNTER_PATH") or None,
            postgres_url=(source.get("BOOND_POSTGRES_URL") or "").rstrip("/") or None,
            postgres_database=source.get("BOOND_POSTGRES_DATABASE") or None,
            postgres_user=source.get("BOOND_POSTGRES_USER") or None,
            postgres_password=secret("BOOND_POSTGRES_PASSWORD"),
            postgres_schema=source.get("BOOND_POSTGRES_SCHEMA") or "raw",
            inactive_resource_states=_states(
                source.get("BOOND_INACTIVE_RESOURCE_STATES") or "0,5", "BOOND_INACTIVE_RESOURCE_STATES"
            ),
            **common,
        )
