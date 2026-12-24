# SPDX-License-Identifier: Apache-2.0
"""The member's own BoondManager API user token (core ADR 0278).

The platform sends it, on a call made for a person, in `X-Tranibor-Member-Secret-User-Token`. It is read once per
tool call (`BoondServer.call_tool`), held in a context variable for that call only, and used to sign the call sent
to BoondManager. It is never an environment variable, never logged, never put in a tool result or an error: it is
registered with `redaction` as soon as it is read, so a log line that quotes it is masked.

The server cannot tell a call with no person from a person who has set nothing (the platform sends nothing in both
cases), so there is NO organisation-level user token and no fallback: a call without the header is `not linked`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from pydantic import SecretStr

from .errors import NotLinked
from .redaction import remember

#: The header the platform carries the member's `user_token` field in (core ADR 0278 §5: underscores as hyphens).
MEMBER_TOKEN_HEADER = "X-Tranibor-Member-Secret-User-Token"  # noqa: S105 - a header name, not a secret
NOT_LINKED = (
    "add your BoondManager API user token in My account > linked accounts on Tranibor "
    "(this call needs the token of the person it is made for)"
)

#: The header the platform carries the address of the person the call is made for in (core ADR 0339), next to
#: their token, because the descriptor declares `member_email`. Not a secret: it is who the call is for.
MEMBER_EMAIL_HEADER = "X-Tranibor-Member-Email"

_current: ContextVar[SecretStr | None] = ContextVar("boond_member_token", default=None)


def token_from_headers(headers: Mapping[str, str] | None) -> SecretStr | None:
    """The member's token of this request, or `None` when the header is absent or empty."""
    if not headers:
        return None
    wanted = MEMBER_TOKEN_HEADER.lower()
    for name, value in headers.items():
        if name.lower() == wanted and value.strip():
            remember(value.strip())

            return SecretStr(value.strip())
    return None


def email_from_headers(headers: Mapping[str, str] | None) -> str | None:
    """The address of the person this call is made for, or `None` when the platform sent none."""
    if not headers:
        return None
    wanted = MEMBER_EMAIL_HEADER.lower()
    for name, value in headers.items():
        if name.lower() == wanted and value.strip():
            return value.strip()
    return None


def has_token() -> bool:
    """Whether this call carries the member's own token (the check of their identity needs one)."""
    return _current.get() is not None


@contextmanager
def acting_with(token: SecretStr | None) -> Iterator[None]:
    """Hold `token` as the current call's member token (reset on exit, so it never leaks to the next call)."""
    reset = _current.set(token)
    try:
        yield
    finally:
        _current.reset(reset)


def current_token() -> str:
    """The token to sign the call with; `NotLinked` when the call carries none. Never falls back."""
    token = _current.get()
    if token is None:
        raise NotLinked(NOT_LINKED)
    return token.get_secret_value()
