# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

`PENNYLANE_API_TOKEN` is a company API token of Pennylane's API v2 (a static bearer token with granular scopes), sealed
by the platform. The server reaches one host, `app.pennylane.com`, fixed here: an administrator cannot point the
token at another. `PENNYLANE_FAKE=1` replaces Pennylane with a seeded in-memory company: no account needed.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses to
start without it, except on the fake with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly. An older core sets
`CHOREGOS_SERVER_TOKEN`, still read when the new name is absent (and `CHOREGOS_SERVER_INSECURE_DEV` likewise).
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The only API the server calls. Fixed, not configurable.
API_URL = "https://app.pennylane.com/api/external/v2"

DEFAULT_INSTANCE = "pennylane"
#: Pages of 100 a scan may read before the answer is refused as too large (6 000 rows).
DEFAULT_MAX_SCAN_PAGES = 60


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    """The value of the first of `names` set to something, else empty."""
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    #: The bearer token the platform presents on every call but the health probe (ADR 0094).
    server_token: SecretStr | None = None
    #: `TRANIBOR_SERVER_INSECURE_DEV=1`: no token, accepted on the fake only.
    insecure_dev: bool = False
    #: The company API token of Pennylane; absent on the fake.
    api_token: SecretStr | None = None
    #: What `get_provider` calls this instance (the connector's name).
    instance: str = DEFAULT_INSTANCE
    max_scan_pages: int = DEFAULT_MAX_SCAN_PAGES

    def require_server_token(self) -> SecretStr | None:
        """The token every call must carry; `None` only on the fake in explicit insecure dev mode."""
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN (or an older core's CHOREGOS_SERVER_TOKEN) is not set: the server refuses "
            "to start without the platform's token (only PENNYLANE_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 "
            "runs without it)"
        )

    def require_api_token(self) -> SecretStr:
        if self.api_token is None or not self.api_token.get_secret_value():
            raise ValueError("PENNYLANE_API_TOKEN is not set: the server has no credential to read Pennylane with")
        return self.api_token

    @staticmethod
    def from_env(env: Mapping[str, str]) -> Settings:
        fake = env.get("PENNYLANE_FAKE", "") == "1"
        token = _first(env, TOKEN_ENVS)
        api = env.get("PENNYLANE_API_TOKEN", "").strip()
        try:
            pages = int(env.get("PENNYLANE_MAX_SCAN_PAGES", "") or DEFAULT_MAX_SCAN_PAGES)
        except ValueError as exc:
            raise ValueError("PENNYLANE_MAX_SCAN_PAGES is not a number") from exc
        if not 1 <= pages <= 500:
            raise ValueError("PENNYLANE_MAX_SCAN_PAGES is between 1 and 500")
        instance = env.get("PENNYLANE_INSTANCE", "").strip() or DEFAULT_INSTANCE
        if not fake and not api:
            raise ValueError("PENNYLANE_API_TOKEN is not set: the server has no credential to read Pennylane with")
        return Settings(
            fake=fake,
            port=int(env.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(env, INSECURE_DEV_ENVS) == "1",
            api_token=SecretStr(api) if api else None,
            instance=instance,
            max_scan_pages=pages,
        )
