# SPDX-License-Identifier: Apache-2.0
"""Bluesky's XRPC API, as the member the call is made for.

A member is a handle and an app password, sent by the platform for one call. The server opens a session with them
(`com.atproto.server.createSession`) and keeps its access token in memory, keyed by a hash of the pair, for at most an
hour: Bluesky limits how often an account may open a session, so a session per call would lock the account out. The
password itself is never kept. Every call goes to the organisation's `pds_url` only; reads of the network
(`app.bsky.*`) are answered through it.

What each answer means for the caller:

- a refused handle or app password, or a session Bluesky no longer accepts twice in a row: `identity_unavailable`;
- `ExpiredToken`: the session is opened again once, then the call is made again once;
- `RecordNotFound`, `NotFound` and 404: `not_found`; `InvalidSwap`: `conflict`;
- 429: `rate_limited`, never retried here;
- any other 400 to 499: `refused: rejected`, with Bluesky's error name, never its message;
- 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
SESSION_SECONDS = 3600
#: An app password as Bluesky shows it: four groups of four. An account's own password never passes.
APP_PASSWORD = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}$")
HANDLE = re.compile(r"^@?([a-z0-9][a-z0-9.-]{0,252}[a-z0-9]|did:[a-z]+:[a-zA-Z0-9._:%-]{1,2000})$")
NOT_FOUND = frozenset({"RecordNotFound", "NotFound", "PostNotFound"})


@dataclass(frozen=True, slots=True)
class Member:
    handle: str
    app_password: str


@dataclass(slots=True)
class Session:
    did: str
    handle: str
    access: str
    until: float


def check_member(handle: str, app_password: str) -> Member:
    handle = handle.strip().lower()
    match = HANDLE.match(handle)
    if not match:
        raise Failure("identity_unavailable", "the Bluesky handle given in My account is not a handle")
    if not APP_PASSWORD.match(app_password.strip()):
        raise Failure(
            "identity_unavailable",
            "what was given in My account is not a Bluesky app password (xxxx-xxxx-xxxx-xxxx): create one in "
            "Bluesky, Settings, Privacy and security, App passwords; never give the account's own password",
        )
    return Member(match.group(1), app_password.strip())


def _error_name(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error") or "")[:60] if isinstance(body, dict) else ""


def _stale(response: httpx.Response) -> bool:
    """A session Bluesky no longer takes: open another one."""
    return response.status_code == 401 or (
        response.status_code == 400 and _error_name(response) in ("ExpiredToken", "InvalidToken")
    )


class Xrpc:
    def __init__(self, pds_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.pds_url = pds_url
        self.transport = transport
        self.sessions: dict[str, Session] = {}

    @staticmethod
    def _key(member: Member) -> str:
        return hashlib.sha256(f"{member.handle}\0{member.app_password}".encode()).hexdigest()

    async def _send(
        self,
        method: str,
        nsid: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        access: str | None = None,
    ) -> httpx.Response:
        headers = {"Accept": "application/json"}
        if access:
            headers["Authorization"] = f"Bearer {access}"
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                return await http.request(
                    method, f"{self.pds_url}/xrpc/{nsid}", params=params, json=body, headers=headers
                )
        except httpx.HTTPError:
            raise Failure("backend_error", "Bluesky could not be reached") from None

    async def session(self, member: Member, *, fresh: bool = False) -> Session:
        key = self._key(member)
        held = self.sessions.get(key)
        if held is not None and not fresh and held.until > time.monotonic():
            return held
        response = await self._send(
            "POST",
            "com.atproto.server.createSession",
            body={"identifier": member.handle, "password": member.app_password},
        )
        if response.status_code == 429:
            raise Failure("rate_limited", "Bluesky limits how often an account signs in: try again later", 429)
        if response.status_code in (400, 401):
            self.sessions.pop(key, None)
            raise Failure(
                "identity_unavailable",
                "Bluesky refused the handle and app password: the member types them again in My account",
                response.status_code,
            )
        body = self._json(self._checked(response))
        did, handle, access = body.get("did"), body.get("handle"), body.get("accessJwt")
        if not (isinstance(did, str) and isinstance(access, str) and did.startswith("did:")):
            raise Failure("backend_error", "Bluesky opened a session without saying whose")
        opened = Session(did, str(handle or member.handle), access, time.monotonic() + SESSION_SECONDS)
        self.sessions[key] = opened
        return opened

    async def call(
        self,
        member: Member,
        method: str,
        nsid: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        opened = await self.session(member)
        response = await self._send(method, nsid, params=params, body=body, access=opened.access)
        if _stale(response):
            opened = await self.session(member, fresh=True)
            response = await self._send(method, nsid, params=params, body=body, access=opened.access)
            if _stale(response):
                raise Failure(
                    "identity_unavailable",
                    "Bluesky refused the member's session: they type their app password again in My account",
                    response.status_code,
                )
        return self._json(self._checked(response))

    @staticmethod
    def _checked(response: httpx.Response) -> httpx.Response:
        status = response.status_code
        if status < 400:
            return response
        name = _error_name(response)
        detail = f" ({name})" if name else ""
        if status == 404 or name in NOT_FOUND:
            raise Failure("not_found", f"Bluesky has no such record{detail}", status)
        if name == "InvalidSwap":
            raise Failure("conflict", f"Bluesky refused it as a conflict{detail}", status)
        if status == 429:
            raise Failure("rate_limited", "Bluesky asked to wait: try again later, not at once", status)
        if status == 401:
            raise Failure("identity_unavailable", "Bluesky refused the member's session", status)
        if status == 403:
            raise refused("forbidden", f"Bluesky refused this for the member{detail}")
        if status < 500:
            raise refused("rejected", f"Bluesky rejected the request with {status}{detail}")
        raise Failure("backend_error", f"Bluesky answered {status}", status)

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        if not response.content:
            return {}
        try:
            body = response.json()
        except ValueError:
            raise Failure("backend_error", "Bluesky answered something that is not JSON") from None
        if not isinstance(body, dict):
            raise Failure("backend_error", "Bluesky answered something that is not an object")
        return body
