# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

- `refused`: refused before anything was sent (`invalid`, `bad_query`, `too_many`), or a source refused the request
  itself (`rejected`), or a kind of search this instance cannot serve (`not_supported`: GitHub discussions need the
  connector's `github_token`).
- `not_found`: the source has no such item or repository.
- `rate_limited`: the source asked to wait. Never retried here: the agent says the watch is incomplete.
- `backend_error`: the source answered something else, or could not be reached.
"""

from __future__ import annotations

from typing import Literal

Code = Literal["refused", "not_found", "rate_limited", "backend_error"]


class Failure(Exception):
    """A typed failure. Its message never carries a token, nor a body a source returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def refused(reason: str, message: str) -> Failure:
    """`refused: <reason>: <why>`."""
    return Failure("refused", f"{reason}: {message}")
