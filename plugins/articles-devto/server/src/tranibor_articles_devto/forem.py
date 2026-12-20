# SPDX-License-Identifier: Apache-2.0
"""dev.to's API (Forem API v1), as the organisation's account.

Every request carries the account's API key in `api-key` and asks for version 1
(`Accept: application/vnd.forem.api-v1+json`). What each status means for the caller:

- 401: the key is refused (`refused: unauthorized`: the administrator renews it);
- 403: `refused: forbidden`; 404: `not_found`; 409: `conflict`;
- 422: `refused: rejected`, with dev.to's reason (a title too long, a tag refused);
- 429: `rate_limited`, never retried here;
- anything else from 400 to 499: `refused: rejected`; 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

from typing import Any

import httpx

from .config import API_URL
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
ACCEPT = "application/vnd.forem.api-v1+json"


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return " ".join(str(error).split())[:200] if error else ""


class Forem:
    """One process's client of dev.to; the key is the organisation's, sent to dev.to only."""

    def __init__(self, api_key: str | None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key = api_key
        self.transport = transport

    async def call(
        self, method: str, path: str, *, query: dict[str, str] | None = None, body: dict[str, Any] | None = None
    ) -> Any:
        if not self.api_key:
            raise refused("not_configured", "the connector has no dev.to API key (`api_key`): an administrator sets it")
        headers = {"api-key": self.api_key, "Accept": ACCEPT}
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                response = await http.request(method, f"{API_URL}{path}", params=query, headers=headers, json=body)
        except httpx.HTTPError:
            raise Failure("backend_error", "dev.to could not be reached") from None
        status = response.status_code
        if status >= 400:
            reason = _reason(response)
            detail = f" ({reason})" if reason else ""
            if status == 401:
                raise refused("unauthorized", "dev.to refused the account's API key: an administrator renews it")
            if status == 403:
                raise refused("forbidden", f"dev.to refused this to the account{detail}")
            if status == 404:
                raise Failure("not_found", "dev.to has no such article of the account", status)
            if status == 409:
                raise Failure("conflict", f"dev.to refused it as a conflict{detail}", status)
            if status == 429:
                raise Failure("rate_limited", "dev.to asked to wait: try again later, not at once", status)
            if status < 500:
                raise refused("rejected", f"dev.to rejected the request with {status}{detail}")
            raise Failure("backend_error", f"dev.to answered {status}", status)
        if status == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise Failure("backend_error", "dev.to answered something that is not JSON") from None
