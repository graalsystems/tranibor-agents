# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

- `identity_unavailable`: the person's Atlassian email and API token did not come with the call (they have set none,
  or only one of the two), or Confluence refused them (401: a token that was revoked, expired or mistyped). The
  server has no identity of its own and never calls Confluence without the person's credentials. The message says
  where to set them.
- `invalid_arguments`: refused before any call to Confluence (or by Confluence, for a request it cannot parse).
- `forbidden`: Confluence refused the person (403: a deactivated account, a token without access, a policy).
- `not_found`: the page or space does not exist, or the person may not see it (Confluence does not tell, and
  neither does this server).
- `unsupported_format`: the document exists and the person may see it, but this server cannot render it as text.
- `too_large`: Confluence answered more than this server reads.
- `rate_limited`, `upstream_error`: what Confluence answered, or that it could not be reached.
"""

from __future__ import annotations

from typing import Literal

Code = Literal[
    "identity_unavailable",
    "invalid_arguments",
    "forbidden",
    "not_found",
    "unsupported_format",
    "too_large",
    "rate_limited",
    "upstream_error",
]


class Failure(Exception):
    """A typed failure. Its message never carries a credential, nor a body Confluence returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def invalid(message: str) -> Failure:
    return Failure("invalid_arguments", message)
