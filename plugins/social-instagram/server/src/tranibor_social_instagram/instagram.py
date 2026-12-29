# SPDX-License-Identifier: Apache-2.0
"""Instagram's API with Instagram Login (`graph.instagram.com`), as the member the call is made for.

Every request carries the member's own access token in its `Authorization` header, never in the address, and nothing
else. What Meta's answers mean for the caller:

- 401, or Graph error 190 (whatever the status): the token is no longer good (`identity_unavailable`);
- 403, or errors 3, 10 and 200 to 299: `refused: forbidden` (a permission the token lacks);
- 404, or error 100 with subcode 33: `not_found`;
- 429, or errors 4, 17, 32 and 613, or 9 (the account's 24-hour ceiling): `rate_limited`, never retried here;
- anything else from 400 to 499: `refused: rejected`, with Meta's code and never its body;
- 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from .config import API_URL
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(60.0, connect=5.0)
#: An Instagram id: a number written as text.
NUMERIC_ID = re.compile(r"^[0-9]{1,30}$")
_EXPIRED = {190}
_LIMITS = {4, 9, 17, 32, 613}


def _error(response: httpx.Response) -> tuple[int, int]:
    """Graph's own error code and subcode; zeros without one."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return 0, 0
    if not isinstance(error, dict):
        return 0, 0
    code, subcode = error.get("code"), error.get("error_subcode")
    return code if isinstance(code, int) else 0, subcode if isinstance(subcode, int) else 0


def _raise(response: httpx.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    code, subcode = _error(response)
    if status == 401 or code in _EXPIRED:
        raise Failure(
            "identity_unavailable",
            "Instagram refused the member's access token (60 days old, or revoked): they generate a new one and type "
            "it in My account",
            status,
        )
    if status == 429 or code in _LIMITS:
        raise Failure("rate_limited", "Instagram asked to wait: try again later, not at once", status)
    if status == 403 or code in (3, 10) or 200 <= code < 300:
        raise refused("forbidden", "Instagram refused this for the account (a permission the token lacks?)")
    if status == 404 or (code, subcode) == (100, 33):
        raise Failure("not_found", "Instagram has no such post for this account", status)
    if status < 500:
        raise refused("rejected", f"Instagram rejected the request with {status} (code {code}, {subcode})")
    raise Failure("backend_error", f"Instagram answered {status}", status)


class Instagram:
    def __init__(self, api_version: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base = f"{API_URL}/{api_version}"
        self.transport = transport

    async def request(
        self, token: str, method: str, path: str, *, query: dict[str, str] | None = None, body: Any = None
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                response = await http.request(method, f"{self.base}{path}", params=query, json=body, headers=headers)
        except httpx.HTTPError:
            raise Failure("backend_error", "Instagram could not be reached") from None
        _raise(response)
        try:
            answer = response.json()
        except ValueError:
            raise Failure("backend_error", "Instagram answered something that is not JSON") from None
        if not isinstance(answer, dict):
            raise Failure("backend_error", "Instagram answered something unexpected")
        return answer
