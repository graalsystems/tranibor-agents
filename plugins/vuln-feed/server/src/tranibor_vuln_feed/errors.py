# SPDX-License-Identifier: Apache-2.0
"""The ways a call fails: the feed cannot be read (or read as `vulnerability-feed/1`), or it does not know what
was asked."""

from __future__ import annotations

from typing import Literal

#: Why the feed could not be read: no answer in time, no answer or an HTTP error, or a document that is not a
#: valid `vulnerability-feed/1`.
Cause = Literal["timeout", "unreachable", "invalid"]


class FeedUnavailable(Exception):
    """The feed could not be fetched, or what it answered is not a valid `vulnerability-feed/1` document."""

    def __init__(self, message: str, cause: Cause) -> None:
        super().__init__(message)
        self.cause: Cause = cause


class NotFound(Exception):
    """The feed does not hold the asset or the finding asked for."""
