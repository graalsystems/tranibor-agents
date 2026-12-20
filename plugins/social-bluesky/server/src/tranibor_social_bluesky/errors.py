# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

The codes are the profile's (`plugins/social/profiles/PROFILE.md`):

- `identity_unavailable`: the call carries no member's handle and app password, or Bluesky refused them. The server
  has no identity of its own: the member types them again in My account.
- `refused`: refused before anything reached Bluesky (`not_an_author`, `too_long`, `title_required`, `bad_cursor`,
  `invalid`), or Bluesky refused the request itself (`rejected`).
- `not_found`, `conflict`: what Bluesky answered.
- `rate_limited`: Bluesky asked to wait, or this server's own daily ceiling of publications is reached.
- `backend_error`: Bluesky answered something else, or could not be reached.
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
    """A typed failure. Its message never carries a password, a session token, nor a body Bluesky returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>`, the form the profile names (`refused: not_an_author`)."""
    return Failure("refused", f"{reason}: {message}")
