# SPDX-License-Identifier: Apache-2.0
"""The profile's typed errors, each reaching the agent as `<code>: <message>` (PROFILE.md, "Rules")."""

from __future__ import annotations


class ProfileError(Exception):
    code = "backend_error"

    def __str__(self) -> str:
        return f"{self.code}: {super().__str__()}"


class Refused(ProfileError):
    """The call breaks a rule; nothing reached Pennylane. The message never carries a credential."""

    code = "refused"


class NotFound(ProfileError):
    code = "not_found"


class NotSupported(ProfileError):
    code = "not_supported"


class BackendError(ProfileError):
    """Pennylane failed, refused the token, or answered something unexpected (`status` 0: unreachable)."""

    code = "backend_error"

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
