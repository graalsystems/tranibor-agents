# SPDX-License-Identifier: Apache-2.0
"""The ways a call fails. None of their messages ever holds the password or a server's own words about it."""

from __future__ import annotations


class Refused(Exception):
    """A final refusal: the request, the configuration or the mailbox says no. Nothing was changed."""


class Unreachable(Exception):
    """The mail server did not answer, or said "later". Nothing was changed: the call may be made again."""


class InDoubt(Exception):
    """The request left and nobody knows whether it was carried out: it must not be made again."""
