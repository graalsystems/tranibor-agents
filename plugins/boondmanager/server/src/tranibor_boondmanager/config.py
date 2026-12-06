# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

BoondManager's external API authenticates a client application with a JWT in `X-Jwt-Client-Boondmanager`:
HS256 over `{"userToken", "clientToken"}`, signed with the client key. The user token identifies the API user
(the procedure has it created with minimal rights); the client token and key identify the application.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094). The server refuses to start without it, except on the
fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. `BOONDMANAGER_FAKE=1` replaces BoondManager with a
seeded in-memory firm, so tests, demos and evals need no account.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")  # former name, read until 0.32.0 (ADR 0226)
INSECURE_DEV_ENVS = (
    "TRANIBOR_SERVER_INSECURE_DEV",
    "CHOREGOS_SERVER_INSECURE_DEV",
)  # former name, read until 0.32.0 (ADR 0226)
INSTANCE_ENV = "TRANIBOR_INSTANCE_NAME"

DEFAULT_URL = "https://ui.boondmanager.com/api"
FAKE_URL = "https://boond.fake.example/api"
#: The hosts a configured URL may name: BoondManager's cloud only. A self-hosted instance is a new egress host,
#: so a new version of this plugin, never a field.
ALLOWED_HOSTS = ("ui.boondmanager.com",)
ENTITY_ID = re.compile(r"^[0-9]{1,10}$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    instance: str = "boondmanager"
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False
    url: str = DEFAULT_URL
    user_token: SecretStr = SecretStr("")
    client_token: SecretStr = SecretStr("")
    client_key: SecretStr = SecretStr("")
    #: The agencies (legal entities) served; empty serves every agency the API user may read.
    entities: tuple[str, ...] = ()
    #: The id, in the tenant's `setting.taxRates` dictionary, of the VAT rate a draft's lines carry: BoondManager
    #: computes the tax from it. None: drafts are `not_supported` until an administrator sets it.
    tax_rate_id: int | None = None

    def require_server_token(self) -> SecretStr | None:
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only BOONDMANAGER_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 "
            "runs without it)"
        )

    def require_account(self) -> None:
        for variable, present in (
            ("BOONDMANAGER_USER_TOKEN", bool(self.user_token.get_secret_value())),
            ("BOONDMANAGER_CLIENT_TOKEN", bool(self.client_token.get_secret_value())),
            ("BOONDMANAGER_CLIENT_KEY", bool(self.client_key.get_secret_value())),
        ):
            if not present:
                raise ValueError(f"{variable} is not set: the server needs it to reach BoondManager")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        fake = source.get("BOONDMANAGER_FAKE", "") in ("1", "true", "yes")
        url = (source.get("BOONDMANAGER_URL", "") or DEFAULT_URL).rstrip("/")
        parsed = urlparse(url)
        if not fake and (parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS or parsed.path != "/api"):
            raise ValueError(f"BOONDMANAGER_URL must be https://<one of {', '.join(ALLOWED_HOSTS)}>/api, not {url!r}")
        entities = tuple(
            dict.fromkeys(e.strip() for e in source.get("BOONDMANAGER_ENTITIES", "").split(",") if e.strip())
        )
        for entity in entities:
            if not ENTITY_ID.fullmatch(entity):
                raise ValueError(f"BOONDMANAGER_ENTITIES: {entity!r} is not an agency id")
        raw_rate = source.get("BOONDMANAGER_TAX_RATE_ID", "").strip()
        if raw_rate and not raw_rate.isdigit():
            raise ValueError("BOONDMANAGER_TAX_RATE_ID must be the id of a VAT rate in setting.taxRates, e.g. 1")
        return cls(
            fake=fake,
            instance=source.get(INSTANCE_ENV, "") or "boondmanager",
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            url=FAKE_URL if fake else url,
            user_token=SecretStr("fake-user-token" if fake else source.get("BOONDMANAGER_USER_TOKEN", "")),
            client_token=SecretStr("fake-client-token" if fake else source.get("BOONDMANAGER_CLIENT_TOKEN", "")),
            client_key=SecretStr("fake-client-key" if fake else source.get("BOONDMANAGER_CLIENT_KEY", "")),
            entities=entities,
            tax_rate_id=1 if fake else (int(raw_rate) if raw_rate else None),
        )
