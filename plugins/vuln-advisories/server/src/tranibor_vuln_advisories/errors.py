# SPDX-License-Identifier: Apache-2.0
"""The ways a call fails: refused before any request leaves, unknown to every source, or a source that cannot
answer."""

from __future__ import annotations


class SourceError(Exception):
    """A source answered with an error or not at all."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class NotFound(Exception):
    """Every source that answered says it does not know the id."""


class Refused(ValueError):
    """The request breaks a rule of this server (an id that is no vulnerability id, a disabled source...).

    Raised before anything is sent: a refused request never leaves the server."""
