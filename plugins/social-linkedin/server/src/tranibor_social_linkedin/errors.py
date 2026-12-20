# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

The codes are the profile's (`plugins/social/profiles/PROFILE.md`):

- `identity_unavailable`: no person's token came with the call, or LinkedIn refused it (expired, revoked). The server
  has no identity of its own and never calls LinkedIn without the person's token: the person reconnects their account.
- `refused`: refused before anything reached LinkedIn (`not_an_author`, `too_long`, `title_required`, `bad_cursor`,
  `invalid`), or LinkedIn refused the request itself (`forbidden`, `rejected`).
- `not_found`, `conflict`: what LinkedIn answered.
- `not_supported`: LinkedIn has no honest equivalent for this author (a member's post's comments or figures).
- `rate_limited`: LinkedIn asked to wait, or this server's own daily ceiling of publications is reached. Never retried
  at once: on LinkedIn a burst after a 429 restricts the account.
- `backend_error`: LinkedIn answered something else, or could not be reached.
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
    """A typed failure. Its message never carries a token, nor a body LinkedIn returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>`, the form the profile names (`refused: not_an_author`)."""
    return Failure("refused", f"{reason}: {message}")
