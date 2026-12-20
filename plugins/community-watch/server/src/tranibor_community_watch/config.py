# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

Every source is public: Hacker News through Algolia's search API, GitHub's REST and GraphQL APIs. The server needs no
account. The connector's optional `github_token` (a sealed secret) raises GitHub's limit from 60 calls an hour to
5,000 and opens the search of discussions, which GitHub serves to an authenticated caller only; give it a token that
can read public repositories and nothing else.

`TRANIBOR_SERVER_TOKEN` is the platform's (ADR 0094): the bearer token it presents on every call. The server refuses
to start without it, except on the fake sources with `TRANIBOR_SERVER_INSECURE_DEV=1` said explicitly.
`COMMUNITY_WATCH_FAKE=1` replaces both sources with seeded in-memory ones, so tests and demos need no network.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

#: The platform's token variable, the current core's name first, then an older core's.
TOKEN_ENVS = ("TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN")
INSECURE_DEV_ENVS = ("TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV")

#: The only hosts the server calls. Fixed, not configurable.
HN_URL = "https://hn.algolia.com/api/v1"
GITHUB_URL = "https://api.github.com"
USER_AGENT = "tranibor-community-watch"
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def _first(source: Mapping[str, str], names: tuple[str, ...]) -> str:
    return next((source[name] for name in names if source.get(name)), "")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    fake: bool = False
    port: int = 8080
    server_token: SecretStr | None = None
    insecure_dev: bool = False
    #: Optional: GitHub's limit is 60 calls an hour without it, and discussions are searched only with it.
    github_token: SecretStr | None = None
    #: The organisation's own GitHub organisations: a mention inside them is not the public talking.
    own_organisations: tuple[str, ...] = ()

    def require_server_token(self) -> SecretStr | None:
        if self.server_token is not None and self.server_token.get_secret_value():
            return self.server_token
        if self.fake and self.insecure_dev:
            return None
        raise ValueError(
            "TRANIBOR_SERVER_TOKEN is not set: the server refuses to start without the platform's token (only "
            "COMMUNITY_WATCH_FAKE=1 with TRANIBOR_SERVER_INSECURE_DEV=1 runs without it)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        token = _first(source, TOKEN_ENVS)
        github = source.get("COMMUNITY_WATCH_GITHUB_TOKEN", "").strip()
        owners = tuple(o.strip() for o in source.get("COMMUNITY_WATCH_OWN_ORGANISATIONS", "").split(",") if o.strip())
        if len(owners) > 10 or not all(_LOGIN.match(o) for o in owners):
            raise ValueError("COMMUNITY_WATCH_OWN_ORGANISATIONS is up to 10 GitHub organisation names, comma separated")
        return cls(
            fake=source.get("COMMUNITY_WATCH_FAKE", "") in ("1", "true", "yes"),
            port=int(source.get("PORT", "8080")),
            server_token=SecretStr(token) if token else None,
            insecure_dev=_first(source, INSECURE_DEV_ENVS) == "1",
            github_token=SecretStr(github) if github else None,
            own_organisations=owners,
        )
