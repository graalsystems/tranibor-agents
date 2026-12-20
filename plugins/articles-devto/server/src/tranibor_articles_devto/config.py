# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The server publishes as ONE dev.to account, the organisation's: its API key comes from the connector's sealed secret
(`api_key`, delivered as `DEVTO_API_KEY`) and is sent to dev.to only. Without it the server starts and every call to
dev.to answers `refused: not_configured`, so a connector installed before its key is set says what is missing.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses to
start without it, except on the fake platform with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly, for a local demo.
`DEVTO_FAKE=1` replaces dev.to with a seeded in-memory platform, so tests and demos need no account.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The only host the server calls. Fixed, not configurable: an administrator cannot send the key elsewhere.
API_URL = "https://dev.to/api"
DEFAULT_DAILY_WRITES = 10


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake platform only.
    insecure_dev: bool = False
    #: The organisation's dev.to API key.
    api_key: SecretStr | None = None
    #: The most drafts and publications this server writes in one UTC day; one beyond is `rate_limited`, not sent.
    daily_write_limit: int = DEFAULT_DAILY_WRITES
    instance: str = "devto"
    entity: str = ""

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake platform in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "DEVTO_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        key = source.get("DEVTO_API_KEY", "").strip()
        limit = source.get("DEVTO_DAILY_WRITE_LIMIT", "").strip()
        if limit and (not limit.isdigit() or not 1 <= int(limit) <= 100):
            raise ValueError("DEVTO_DAILY_WRITE_LIMIT is a whole number from 1 to 100")
        return cls(
            fake=source.get("DEVTO_FAKE", "") in ("1", "true", "yes"),
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            api_key=SecretStr(key) if key else None,
            daily_write_limit=int(limit) if limit else DEFAULT_DAILY_WRITES,
            instance=source.get("DEVTO_INSTANCE", "").strip() or "devto",
            entity=source.get("DEVTO_ENTITY", "").strip(),
        )
