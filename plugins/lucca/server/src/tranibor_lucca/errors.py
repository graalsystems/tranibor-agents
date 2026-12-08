# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The five codes are the profile's
(`hr-admin/hr-admin@1`, PROFILE.md "Errors"); there is no other: nothing is written.

- `refused`: the arguments are wrong (a bad date, a bad cursor, a bank detail), refused before any call to Lucca.
- `not_found`: Lucca has no such object.
- `not_supported`: Lucca has no honest equivalent of what was asked (nothing is approximated), or the answer
  is too large to count honestly.
- `rate_limited`: Lucca's quota is spent and the wait it asks for is longer than this server will hold a call.
- `backend_error`: Lucca could not be reached or refused (an invalid or revoked key, a missing scope, a 5xx,
  an answer that is not what Lucca documents). The message says which; it never carries the token.
"""

from __future__ import annotations

from typing import Literal

Code = Literal["refused", "not_found", "not_supported", "rate_limited", "backend_error"]


class Failure(Exception):
    """A typed failure. Its message never carries a token, nor a body Lucca returned beyond one short line."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(message: str) -> Failure:
    return Failure("refused", message)
