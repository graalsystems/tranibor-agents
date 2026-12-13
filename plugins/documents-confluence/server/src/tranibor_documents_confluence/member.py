# SPDX-License-Identifier: Apache-2.0
"""The person's own Atlassian credentials (core ADR 0278): the account email and an API token.

Each member types them once in My account (the descriptor's `member_secret_fields`: `email` and `api_token`); on a
call made for that person the platform sends them in `X-Tranibor-Member-Secret-Email` and
`X-Tranibor-Member-Secret-Api-Token`, next to its own bearer token. They are the only credentials the server ever
sends to Confluence (as HTTP Basic, to the site's own host), so Confluence applies the person's own permissions: a
space, a page or a restriction they have no right to is not found for them. They are read per call, never an
environment variable, never logged, never returned in a result or an error, and registered with `redaction` as soon
as they are read.

The server cannot tell a call with no person from a person who has set nothing (the platform sends nothing in both
cases), so there is NO organisation-level token and no fallback: a call without them is `identity_unavailable`, and
says where to set them. The platform has no former name for these headers, and none is read.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from .errors import Failure
from .redaction import remember

EMAIL_HEADER = "X-Tranibor-Member-Secret-Email"
TOKEN_HEADER = "X-Tranibor-Member-Secret-Api-Token"  # noqa: S105 - a header name, not a secret
MAX_EMAIL = 254
MAX_TOKEN = 4096
_EMAIL = re.compile(r"^[^\s:@]+@[^\s:@]+$")
WHERE = (
    "set your Atlassian account email and an API token (created at id.atlassian.com, Security, API tokens) in "
    "My account, connector secrets, for this connector"
)


@dataclass(frozen=True)
class Credentials:
    """One person's email and API token. `repr` shows neither."""

    email: str = field(repr=False)
    token: str = field(repr=False)

    def authorization(self) -> str:
        """The `Authorization` header: HTTP Basic, `email:token`."""
        pair = base64.b64encode(f"{self.email}:{self.token}".encode()).decode("ascii")
        return f"Basic {pair}"


def _value(headers: Mapping[str, str] | None, wanted: str) -> str:
    if not headers:
        return ""
    lowered = wanted.lower()
    for name, value in headers.items():
        if name.lower() == lowered and value.strip():
            return value.strip()
    return ""


def credentials_from_headers(headers: Mapping[str, str] | None) -> Credentials:
    """The person's credentials of this call; `identity_unavailable` without both, or with one that cannot be one."""
    email, token = _value(headers, EMAIL_HEADER), _value(headers, TOKEN_HEADER)
    if token:
        remember(token)
    if not email and not token:
        raise Failure("identity_unavailable", f"no credentials came with the call for this person: {WHERE}")
    if not email or not token:
        missing = "email" if not email else "API token"
        raise Failure("identity_unavailable", f"your Atlassian {missing} is not set: {WHERE}")
    if len(email) > MAX_EMAIL or not email.isascii() or not email.isprintable() or not _EMAIL.fullmatch(email):
        raise Failure("identity_unavailable", f"the Atlassian email you set is not an email address: {WHERE}")
    if len(token) > MAX_TOKEN or not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
        raise Failure("identity_unavailable", f"the Atlassian API token you set cannot be a token: {WHERE}")
    return Credentials(email=email, token=token)
