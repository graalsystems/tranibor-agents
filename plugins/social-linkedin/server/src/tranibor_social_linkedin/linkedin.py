# SPDX-License-Identifier: Apache-2.0
"""LinkedIn's REST API, as the person the call is made for.

Every request carries the person's own token and nothing else: the server has no identity of its own. The paths are
LinkedIn's versioned API (`/rest/...`, `LinkedIn-Version`, Rest.li 2.0); for who the person is, `/v2/me` (then
`/v2/userinfo` when the application has only the OpenID Connect product); and `/v2/ugcPosts`, the share API LinkedIn
documents for an application with the self-serve "Share on LinkedIn" product alone. The `/v2` paths carry no version.

What each status means for the caller:

- 401: the person's token is no longer good (`identity_unavailable`: they reconnect their account);
- 403: the application or the person lacks the permission (`refused: forbidden`, or `not_supported` where a whole
  kind of author cannot be served, decided by the caller);
- 404 and 410: `not_found`; 409: `conflict`;
- 429: `rate_limited`, never retried here: a burst after a 429 is what restricts an account;
- anything else from 400 to 499: `refused: rejected`, with LinkedIn's error code, never its body;
- 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlencode

import httpx

from .config import API_URL
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)


def urn_path(urn: str) -> str:
    """A URN as one path segment, as Rest.li 2.0 wants it (`urn%3Ali%3Ashare%3A1`)."""
    return quote(urn, safe="")


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    code = body.get("code") or body.get("serviceErrorCode") or ""
    return str(code)[:60]


class LinkedIn:
    """One process's client of LinkedIn; the token is the call's, never kept."""

    def __init__(self, api_version: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_version = api_version
        self.transport = transport

    async def request(
        self,
        token: str,
        method: str,
        path: str,
        *,
        query: dict[str, str] | str | None = None,
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """One call; a failure is raised typed. `query` as a string is sent as written (a Rest.li `List(...)`)."""
        url = f"{API_URL}{path}"
        if isinstance(query, dict) and query:
            url = f"{url}?{urlencode(query, quote_via=quote)}"
        elif isinstance(query, str) and query:
            url = f"{url}?{query}"
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Restli-Protocol-Version": "2.0.0",
            "Accept": "application/json",
        }
        if path.startswith("/rest/"):
            headers["LinkedIn-Version"] = self.api_version
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                response = await http.request(method, url, headers=headers, json=body)
        except httpx.HTTPError:
            raise Failure("backend_error", "LinkedIn could not be reached") from None
        status = response.status_code
        if status < 400:
            return response
        code = _error_code(response)
        detail = f" ({code})" if code else ""
        if status == 401:
            raise Failure(
                "identity_unavailable",
                "LinkedIn refused the person's token: they reconnect their LinkedIn account in Tranibor",
                status,
            )
        if status == 403:
            raise refused("forbidden", f"LinkedIn refused this for the person or the application{detail}")
        if status in (404, 410):
            raise Failure("not_found", f"LinkedIn has no such object{detail}", status)
        if status == 409:
            raise Failure("conflict", f"LinkedIn refused it as a conflict{detail}", status)
        if status == 429:
            raise Failure("rate_limited", "LinkedIn asked to wait: try again later, not at once", status)
        if status < 500:
            raise refused("rejected", f"LinkedIn rejected the request with {status}{detail}")
        raise Failure("backend_error", f"LinkedIn answered {status}", status)

    async def json(
        self, token: str, method: str, path: str, *, query: dict[str, str] | str | None = None
    ) -> dict[str, Any]:
        response = await self.request(token, method, path, query=query)
        try:
            body = response.json()
        except ValueError:
            raise Failure("backend_error", "LinkedIn answered something that is not JSON") from None
        if not isinstance(body, dict):
            raise Failure("backend_error", "LinkedIn answered something that is not an object")
        return body
