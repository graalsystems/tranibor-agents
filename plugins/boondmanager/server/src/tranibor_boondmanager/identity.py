# SPDX-License-Identifier: Apache-2.0
"""The check that the user token a member typed is their own (option `verify_member_identity`, core ADR 0339).

A member types their BoondManager API user token once in Tranibor (core ADR 0278), and every call made for them
is signed with it. Nothing else says the token is theirs: a member who types a colleague's would read and write
as that colleague. With the option on, the platform sends the address of the person the call is made for
(`X-Tranibor-Member-Email`), the server asks BoondManager whose token it is (`GET /application/current-user`:
its `login` and `email1`), and a call whose token belongs to another account is refused before it reaches
anything.

The answer is kept per token for `TTL` seconds, so the check costs one counted call per token and per hour, not
one per tool call. Only the owner's addresses are kept, under a digest of the token, never the token or the rest
of the answer (which holds the token itself).
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from typing import Any, Final

from .errors import NotLinked
from .member import current_token

#: How long the owner of a token is trusted without asking BoondManager again.
TTL: Final = 3600.0
PATH: Final = "/application/current-user"

NO_ADDRESS = (
    "this connector checks that the BoondManager API user token belongs to the person a call is made for, and "
    "the platform did not say who that is (it needs a Tranibor core that sends the person's address, ADR 0339); "
    "nothing was sent to BoondManager"
)
NOT_YOURS = (
    "the BoondManager API user token given in My account > linked accounts on Tranibor belongs to another "
    "BoondManager account than yours ({email}): give the token of your own BoondManager user; nothing was sent"
)


class NotYours(NotLinked):
    """The token signs for another BoondManager account than the person's: the call is refused, as unlinked."""


class IdentityCheck:
    """Compares the person's address with the owner BoondManager gives for the token, once per token per `ttl`."""

    def __init__(self, client: Any, *, ttl: float = TTL, clock: Callable[[], float] = time.monotonic) -> None:
        self._client = client
        self._ttl = ttl
        self._clock = clock
        self._owners: dict[str, tuple[frozenset[str], float]] = {}

    async def verify(self, email: str | None) -> None:
        """Nothing when the token is the person's; `NotLinked` (`NotYours`) otherwise. Call it with a token held."""
        if not email:
            raise NotLinked(NO_ADDRESS)
        key = hashlib.sha256(current_token().encode()).hexdigest()
        now = self._clock()
        known = self._owners.get(key)
        if known is None or known[1] <= now:
            owners = await self._ask()
            self._owners[key] = (owners, now + self._ttl)
        else:
            owners = known[0]
        if email.casefold() not in owners:
            raise NotYours(NOT_YOURS.format(email=email))

    async def _ask(self) -> frozenset[str]:
        """The addresses of the token's owner: its login and its first e-mail, casefolded. Nothing else is read."""
        body = await self._client.get(PATH)
        data = body.get("data") if isinstance(body, dict) else None
        attributes = data.get("attributes") if isinstance(data, dict) else None
        if not isinstance(attributes, dict):
            return frozenset()
        return frozenset(
            str(attributes[name]).strip().casefold()
            for name in ("login", "email1")
            if isinstance(attributes.get(name), str) and str(attributes[name]).strip()
        )
