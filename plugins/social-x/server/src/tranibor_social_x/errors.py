# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

The codes are the profile's (`plugins/social/profiles/PROFILE.md`):

- `identity_unavailable`: no person's token came with the call, or X refused it (expired, revoked). The server has no
  identity of its own and never calls X without the person's token: the person reconnects their account.
- `refused`: refused before anything reached X (`not_an_author`, `too_long`, `bad_cursor`, `invalid`), or X refused
  the request itself (`forbidden`, `rejected`, `no_credit`: the organisation's X developer account has none left).
- `not_found`: X has no such post. `conflict`: an earlier attempt of the same action got no answer from X, and
  whether it published is not known yet: nothing was sent again.
- `not_supported`: X has no honest equivalent (the replies of a post older than its seven-day search).
- `rate_limited`: X asked to wait, or this server's own daily ceiling of publications is reached. Never retried here.
- `backend_error`: X answered something else, or could not be reached.
"""

from __future__ import annotations

from typing import Literal

Code = Literal[
    "identity_unavailable",
    "refused",
    "not_found",
    "conflict",
    "not_supported",
    "rate_limited",
    "backend_error",
]


class Failure(Exception):
    """A typed failure. Its message never carries a token, nor a body X returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>`, the form the profile names (`refused: not_an_author`)."""
    return Failure("refused", f"{reason}: {message}")
