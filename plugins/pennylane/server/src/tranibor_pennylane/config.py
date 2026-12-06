# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

Pennylane's Company API v2 authenticates with a company token (`Authorization: Bearer`), which carries scopes and
belongs to one company: one instance of this server keeps the books of one company. The procedure has the token
created with read scopes only.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094). The server refuses to start without it, except on the
fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. `PENNYLANE_FAKE=1` replaces Pennylane with a seeded
in-memory company, so tests, demos and evals need no account.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")  # former name, read until 0.32.0 (ADR 0226)
INSECURE_DEV_ENVS = (
    "TRANIBOR_SERVER_INSECURE_DEV",
    "CHOREGOS_SERVER_INSECURE_DEV",
)  # former name, read until 0.32.0 (ADR 0226)
INSTANCE_ENV = "TRANIBOR_INSTANCE_NAME"

#: The only API this server calls. Another host is a new egress host, so a new version of this plugin.
API_URL = "https://app.pennylane.com/api/external/v2"
API_HOST = "app.pennylane.com"
FAKE_URL = "https://pennylane.fake.example/api/external/v2"


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    instance: str = "pennylane"
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False
    url: str = API_URL
    api_token: SecretStr = SecretStr("")

    def require_server_token(self) -> SecretStr | None:
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only PENNYLANE_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 "
            "runs without it)"
        )

    def require_account(self) -> None:
        if not self.api_token.get_secret_value():
            raise ValueError("PENNYLANE_API_TOKEN is not set: the server needs it to reach Pennylane")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        fake = source.get("PENNYLANE_FAKE", "") in ("1", "true", "yes")
        return cls(
            fake=fake,
            instance=source.get(INSTANCE_ENV, "") or "pennylane",
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            url=FAKE_URL if fake else API_URL,
            api_token=SecretStr("fake-pennylane-token" if fake else source.get("PENNYLANE_API_TOKEN", "")),
        )
