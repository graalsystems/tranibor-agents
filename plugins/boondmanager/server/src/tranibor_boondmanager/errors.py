# SPDX-License-Identifier: Apache-2.0
"""How a call fails: the typed errors of the profile (`<code>: <message>`)."""

from __future__ import annotations


class BoondError(Exception):
    """Base of every failure this server reports. `code` is the word the agent reads first."""

    code = "error"

    def __str__(self) -> str:
        return f"{self.code}: {super().__str__()}"


class Refused(BoondError, ValueError):
    """The call breaks a rule of the profile or of this server (a bank detail, a malformed value, a missing action_key,
    a field it does not take), or BoondManager answered 422. Nothing was written."""

    code = "refused"


class NotFound(BoondError):
    """The record the call names does not exist in the system."""

    code = "not_found"


class Conflict(BoondError):
    """The call is well formed but the state of the records forbids it (`conflict: <reason>`)."""

    code = "conflict"


class NotSupported(BoondError):
    """The system has no honest equivalent of what was asked. Nothing was written, nothing approximated."""

    code = "not_supported"


class RateLimited(BoondError):
    """The system's call quota is spent (the daily budget of this server, or the system's own 429).
    Nothing was written by the call that raised it; retry later."""

    code = "rate_limited"


class BackendError(BoondError):
    """Anything else the system answered, or no answer."""

    code = "backend_error"


class Unanswered(BackendError):
    """No answer came: a write that ends so may or may not have been applied, and is never sent again blindly."""


class Forbidden(BackendError):
    """BoondManager answered 403: the member's own rights do not cover this record or this collection."""


class NotLinked(BoondError):
    """The call is made for a person who has not given the server their own BoondManager API user token.
    Nothing was sent to BoondManager (and nothing was counted): no other token is ever substituted."""

    code = "not linked"
