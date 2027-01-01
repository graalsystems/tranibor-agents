# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

- `identity_unavailable`: no person's token came with the call, or Microsoft Graph refused it (expired,
  revoked). The server has no identity of its own and never calls Graph without the person's token.
- `invalid_arguments`: refused before any call to Graph.
- `forbidden`: Graph refused the person (a permission the tenant has not consented to, a policy).
- `not_found`, `rate_limited`, `upstream_error`: what Graph answered, or that it could not be reached.
- `delegation_required`: a write on another person's mailbox or calendar that the connector's `delegations`
  does not name for this person (refused before any call that could send).
- `conflict`: the target already holds something else (a file with other content at the same path), or
  Graph refused for a version conflict.
- `refused`: a Teams message to someone who is not a colleague of the person's own tenant (unknown to its
  directory, or of another tenant): nothing was sent. Or a reply whose `to` is not the sender of the message,
  or to a message whose `replyTo` differs from its sender: nothing was written.
"""

from __future__ import annotations

from typing import Literal

Code = Literal[
    "identity_unavailable",
    "invalid_arguments",
    "forbidden",
    "not_found",
    "rate_limited",
    "upstream_error",
    "delegation_required",
    "conflict",
    "refused",
]


class Failure(Exception):
    """A typed failure. Its message never carries a token, nor a body Graph returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def invalid(message: str) -> Failure:
    return Failure("invalid_arguments", message)
