# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

The codes are the profile's (`plugins/articles/profiles/PROFILE.md`):

- `refused`: refused before anything reached dev.to (`invalid`, `too_long`, `too_many_tags`, `bad_cursor`,
  `not_configured`), or dev.to refused the request (`unauthorized`: the account's API key; `forbidden`; `rejected`).
- `not_found`: no such article of the account.
- `conflict`: what dev.to answered as one.
- `not_supported`: dev.to has no honest equivalent.
- `rate_limited`: dev.to asked to wait, or this server's own daily ceiling of writes is reached. Never retried at once.
- `backend_error`: dev.to answered something else, or could not be reached.
"""

from __future__ import annotations

from typing import Literal

Code = Literal["refused", "not_found", "conflict", "not_supported", "rate_limited", "backend_error"]


class Failure(Exception):
    """A typed failure. Its message never carries the API key."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>`, the form the profile names (`refused: too_long`)."""
    return Failure("refused", f"{reason}: {message}")
