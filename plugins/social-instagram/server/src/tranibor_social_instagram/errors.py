# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

The codes are the profile's (`plugins/social/profiles/PROFILE.md`):

- `identity_unavailable`: the call carries no member's access token, or Instagram refused it (60 days old, revoked).
  The server has no identity of its own: the member generates a new token and types it in My account.
- `refused`: refused before anything reached Instagram (`not_an_author`, `too_long`, `bad_cursor`, `invalid`), or
  Instagram refused the file (`media_rejected`) or the request (`forbidden`, `rejected`).
- `not_found`, `conflict`: what Instagram answered.
- `not_supported`: Instagram has no honest equivalent: a post of a text alone, a deletion.
- `rate_limited`: Instagram asked to wait, or this server's own daily ceiling of publications is reached.
- `backend_error`: Instagram or the media store answered something else, or could not be reached.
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
    """A typed failure. Its message never carries an access token, nor a body Instagram returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>`, the form the profile names (`refused: not_an_author`)."""
    return Failure("refused", f"{reason}: {message}")
