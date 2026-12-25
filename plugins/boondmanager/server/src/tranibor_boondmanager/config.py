# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` and its sealed `secret_fields`
(`servers/boondmanager.yaml`). `BOOND_FAKE=1` replaces BoondManager with a seeded in-memory one
(`BOOND_FAKE_SCENE` picks its data), so tests and demos need no account. The fake is never a configuration
value: only `fake.env` of the descriptor switches it on.

Every read and every write is a call to BoondManager's REST API (`BOOND_BASE_URL`, `BOOND_CLIENT_TOKEN`,
`BOOND_CLIENT_KEY`), signed with the calling member's own API user token (sent per call, never configured here:
core ADR 0278), with `BOOND_DAILY_CALL_LIMIT` as a ceiling on the calls this server sends in one UTC day.

The generic record tools only read until an administrator lists the types to open (`BOOND_WRITABLE_RECORD_TYPES`),
allows deletions separately (`BOOND_ALLOW_DELETE`) and lists the families of sensitive data they may serve
(`BOOND_SENSITIVE_DATA`). `BOOND_SERVE_PAY_VARIABLES` set to false closes `list_pay_variables` for everyone.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0096): the bearer token it presents on every call. The server
refuses to start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. The core
names the variable `TRANIBOR_SERVER_TOKEN` since its rename; an older core sets `CHOREGOS_SERVER_TOKEN`, still
read when the new name is absent (former name, read until 0.32.0, ADR 0226).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr, model_validator

from .crm import OPPORTUNITY_OUTCOME, OUTCOMES
from .engines.fake import scene_name
from .hr import PAY_KINDS, normalise_name
from .mapping import INVOICE_STATE, ORDER_STATUS
from .records.registry import FAMILIES, TYPES, WRITABLE

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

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


#: The profile's values a state code may map to (time-billing's closed lists).
INVOICE_STATE_VALUES = ("draft", "issued", "paid", "cancelled")
ORDER_STATUS_VALUES = ("draft", "active", "closed", "cancelled")


def _state_map(raw: str, name: str, values: tuple[str, ...], default: Mapping[int, str]) -> dict[int, str]:
    """`BOOND_INVOICE_STATES` / `BOOND_ORDER_STATES` / `BOOND_OPPORTUNITY_OUTCOMES`: a JSON object, a state code to
    the profile's value. Set, it REPLACES the measured default whole, so a code can also be taken out."""
    if not raw.strip():
        return dict(default)
    example = '{"0": "draft", "1": "issued", "3": "paid"}'
    try:
        loaded = json.loads(raw)
    except ValueError:
        raise ValueError(f"{name} must be a JSON object such as {example}") from None
    if not isinstance(loaded, dict) or not loaded:
        raise ValueError(f"{name} must be a non-empty JSON object such as {example}")
    out: dict[int, str] = {}
    for code, value in loaded.items():
        if not str(code).strip().isdigit():
            raise ValueError(f"{name}: {code!r} is not a state code (a whole number)")
        if value not in values:
            raise ValueError(f"{name}: {value!r} is not one of {', '.join(values)}")
        out[int(code)] = value
    return out


def _boolean(source: Mapping[str, str], name: str) -> bool:
    """`true`/`false` as the platform writes a boolean field (also `1`/`0`, `yes`/`no`); empty is false."""
    raw = (source.get(name) or "").strip().lower()
    if raw in ("", "false", "0", "no"):
        return False
    if raw in ("true", "1", "yes"):
        return True
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _integer(source: Mapping[str, str], name: str, default: int) -> int:
    raw = source.get(name) or ""
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from None


def _listed(source: Mapping[str, str], name: str, known: Iterable[str]) -> tuple[str, ...]:
    raw = source.get(name) or ""
    listed = tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    unknown = [part for part in listed if part not in known]
    if unknown:
        raise ValueError(f"{name}: {', '.join(unknown)} cannot be opened; it takes {', '.join(known)}")
    return listed


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    scene: str = "default"
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False

    #: BoondManager's REST API (`https://<host>/api`), for every read and write.
    base_url: str | None = None
    client_token: SecretStr | None = None
    client_key: SecretStr | None = None
    #: The `expectedValidator` of every validation, rejection or reopening of an expenses report (it must be a
    #: validator allowed on the report). Optional: without it those three decisions are `not_supported`, and
    #: everything else is served.
    validator_resource_id: int | None = None
    #: Ceiling on the calls this server sends to BoondManager in one UTC day.
    daily_call_limit: int = DEFAULT_DAILY_CALL_LIMIT
    #: The part of that ceiling one person may spend, in percent; `None`: no share.
    daily_call_share_per_person: int | None = None
    #: Where the day's count survives a restart (optional; without it a restart starts the day's count again).
    call_counter_path: str | None = None
    #: The resource states that are `inactive` (BoondManager's state dictionary is tenant-specific).
    inactive_resource_states: tuple[int, ...] = (0, 5)
    #: The name this instance reports in `get_provider` (the platform's connector name is not visible here).
    instance: str = "boondmanager"
    entity: str | None = None
    #: The administrator's own map of an advantage type's name (casefolded) to a kind of pay variable; what it
    #: does not list is classified by `hr.classify`.
    pay_kinds: dict[str, str] = {}
    #: A state code of BoondManager to the profile's value: the tenant's own dictionary, measured defaults.
    invoice_states: dict[int, str] = dict(INVOICE_STATE)
    order_states: dict[int, str] = dict(ORDER_STATUS)
    #: An opportunity stage code to the CRM profile's outcome; a code it does not list is `open`.
    opportunity_outcomes: dict[int, str] = dict(OPPORTUNITY_OUTCOME)
    #: Check, on every call, that the member's user token belongs to the person the call is made for (core ADR
    #: 0339): off by default.
    verify_member_identity: bool = False
    #: Whether `list_pay_variables` answers.
    serve_pay_variables: bool = True
    #: The record types the generic tools may create and update; empty, they only read.
    writable_record_types: tuple[str, ...] = ()
    #: The families of sensitive data the generic tools serve; empty, none is even read.
    sensitive_data: tuple[str, ...] = ()
    #: Whether the records of those types may be deleted too.
    allow_delete: bool = False
    #: Whether the platform asks a generic write what it would do before it makes a card (core ADR 0284). The platform
    #: reads that setting; the server only checks that it is there, for a card without it may not say all it writes.
    asked_first: bool = False

    @model_validator(mode="after")
    def _a_configuration_this_version_serves(self) -> Settings:
        for name in self.writable_record_types:
            family = TYPES[name].family
            if family is not None and family not in self.sensitive_data:
                raise ValueError(f"BOOND_WRITABLE_RECORD_TYPES: {name} needs {family} in BOOND_SENSITIVE_DATA")
        if self.fake:
            return self
        if self.writable_record_types and not self.asked_first:
            raise ValueError(
                "BOOND_WRITABLE_RECORD_TYPES needs `confirm_argument` set to `confirm`: no write without it"
            )
        if self.writable_record_types and not self.verify_member_identity:
            raise ValueError(
                "BOOND_WRITABLE_RECORD_TYPES needs `verify_member_identity`: a token alone does not prove whose it is"
            )
        self._api_connection()
        if self.validator_resource_id is not None and self.validator_resource_id < 1:
            raise ValueError("BOOND_VALIDATOR_RESOURCE_ID must be a resource id, a positive integer")
        if not 1 <= self.daily_call_limit <= MAX_DAILY_CALL_LIMIT:
            raise ValueError(
                f"BOOND_DAILY_CALL_LIMIT must be between 1 and {MAX_DAILY_CALL_LIMIT} "
                "(the infrastructure allows fewer than 2,000 BoondManager calls a day)"
            )
        if self.daily_call_share_per_person is not None and not 1 <= self.daily_call_share_per_person <= 100:
            raise ValueError("BOOND_DAILY_CALL_SHARE_PER_PERSON is a percentage, 1 to 100")
        return self

    def _api_connection(self) -> None:
        """Refuse an incomplete or unsafe connection before anything listens."""
        parts = urlsplit(self.base_url or "")
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("BOOND_BASE_URL must be an https URL, such as https://ui.boondmanager.com/api")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("BOOND_BASE_URL must hold no credential, query or fragment")
        for name, secret in (
            ("BOOND_CLIENT_TOKEN", self.client_token),
            ("BOOND_CLIENT_KEY", self.client_key),
        ):
            if secret is None or not secret.get_secret_value():
                raise ValueError(f"{name} is not set (the organisation's API access)")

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
            "invoice_states": _state_map(
                source.get("BOOND_INVOICE_STATES") or "", "BOOND_INVOICE_STATES", INVOICE_STATE_VALUES, INVOICE_STATE
            ),
            "order_states": _state_map(
                source.get("BOOND_ORDER_STATES") or "", "BOOND_ORDER_STATES", ORDER_STATUS_VALUES, ORDER_STATUS
            ),
            "verify_member_identity": _boolean(source, "BOOND_VERIFY_MEMBER_IDENTITY"),
            "serve_pay_variables": _boolean(source, "BOOND_SERVE_PAY_VARIABLES")
            if source.get("BOOND_SERVE_PAY_VARIABLES")
            else True,
            "opportunity_outcomes": _state_map(
                source.get("BOOND_OPPORTUNITY_OUTCOMES") or "",
                "BOOND_OPPORTUNITY_OUTCOMES",
                OUTCOMES,
                OPPORTUNITY_OUTCOME,
            ),
        }
        if source.get("BOOND_FAKE", "") in ("1", "true", "yes"):
            return cls(
                fake=True,
                scene=scene_name(source.get("BOOND_FAKE_SCENE") or "default"),
                writable_record_types=WRITABLE,
                sensitive_data=tuple(FAMILIES),
                allow_delete=True,
                **common,
            )

        def secret(name: str) -> SecretStr | None:
            return SecretStr(source[name]) if source.get(name) else None

        return cls(
            base_url=(source.get("BOOND_BASE_URL") or "").rstrip("/") or None,
            client_token=secret("BOOND_CLIENT_TOKEN"),
            client_key=secret("BOOND_CLIENT_KEY"),
            validator_resource_id=_integer(source, "BOOND_VALIDATOR_RESOURCE_ID", 0)
            if source.get("BOOND_VALIDATOR_RESOURCE_ID")
            else None,
            daily_call_limit=_integer(source, "BOOND_DAILY_CALL_LIMIT", DEFAULT_DAILY_CALL_LIMIT),
            daily_call_share_per_person=_integer(source, "BOOND_DAILY_CALL_SHARE_PER_PERSON", 0)
            if source.get("BOOND_DAILY_CALL_SHARE_PER_PERSON")
            else None,
            call_counter_path=source.get("BOOND_CALL_COUNTER_PATH") or None,
            writable_record_types=_listed(source, "BOOND_WRITABLE_RECORD_TYPES", WRITABLE),
            sensitive_data=_listed(source, "BOOND_SENSITIVE_DATA", FAMILIES),
            allow_delete=_boolean(source, "BOOND_ALLOW_DELETE"),
            asked_first=source.get("BOOND_CONFIRM_ARGUMENT") == "confirm",
            inactive_resource_states=_states(
                source.get("BOOND_INACTIVE_RESOURCE_STATES") or "0,5", "BOOND_INACTIVE_RESOURCE_STATES"
            ),
            **common,
        )
