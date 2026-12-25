# SPDX-License-Identifier: Apache-2.0
"""X's API v2, as the person the call is made for.

Every request carries the person's own token and nothing else: the server has no identity of its own. What each
status means for the caller (docs.x.com, "Response Codes & Errors"):

- 401: the person's token is no longer good (`identity_unavailable`: they reconnect their account);
- 402: the organisation's X developer account has no credit left (`refused: no_credit`);
- 403: the application or the person may not do this (`refused: forbidden`);
- 404 and 410: `not_found`; 409: `conflict`;
- 429: `rate_limited`, never retried here;
- anything else from 400 to 499: `refused: rejected`;
- 500 and more, or no answer: `backend_error`.

X names a problem by the address in its `type`; its last word (`missing-scopes`) goes into the message, never the
body. A 200 can carry `errors` and no `data`: `one` reads those.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from .config import API_URL
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
_PROBLEM = re.compile(r"/2/problems/([a-z-]{1,60})$")
#: The problems that say the organisation must pay, whatever the status they come with.
_NO_CREDIT = frozenset({"credits-depleted", "spend-cap-reached"})


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        return _mapping(response.json())
    except ValueError:
        return {}


def problem_of(body: dict[str, Any]) -> str:
    """The last word of X's problem type (`missing-scopes`), or empty."""
    match = _PROBLEM.search(str(body.get("type") or ""))
    return match.group(1) if match else ""


class X:
    """One process's client of X; the token is the call's, never kept."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    async def request(
        self,
        token: str,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """One call, its JSON body; a failure is raised typed."""
        sent = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})}
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                response = await http.request(method, f"{API_URL}{path}", params=query, json=body, headers=sent)
        except httpx.HTTPError:
            raise Failure("backend_error", "X could not be reached, or did not answer") from None
        answer = _json(response)
        if response.status_code >= 400:
            raise self._failure(response, problem_of(answer))
        if not answer:
            raise Failure("backend_error", "X answered something that is not a JSON object")
        return answer

    @staticmethod
    def _failure(response: httpx.Response, problem: str) -> Failure:
        status = response.status_code
        detail = f" ({problem})" if problem else ""
        if status == 402 or problem in _NO_CREDIT:
            return refused(
                "no_credit",
                f"the organisation's X developer account has no credit left, or reached its spending limit{detail}: "
                "an administrator settles it in X's Developer Console",
            )
        if status == 401:
            return Failure(
                "identity_unavailable",
                "X refused the person's token: they reconnect their X account in Tranibor",
                status,
            )
        if status == 403:
            return refused("forbidden", f"X refused this for the person or the application{detail}")
        if status in (404, 410):
            return Failure("not_found", f"X has no such object{detail}", status)
        if status == 409:
            return Failure("conflict", f"X refused it as a conflict{detail}", status)
        if status == 429:
            after = response.headers.get("retry-after", "")
            wait = f"in {after} seconds" if after.isascii() and after.isdigit() else "later"
            return Failure("rate_limited", f"X asked to wait{detail}: try again {wait}, not at once", status)
        if status < 500:
            return refused("rejected", f"X rejected the request with {status}{detail}")
        return Failure("backend_error", f"X answered {status}", status)

    async def one(self, token: str, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        """The one object of a read. X answers 200 with `errors` and no `data` for a post that is gone."""
        answer = await self.request(token, "GET", path, query=query)
        data = answer.get("data")
        if isinstance(data, dict) and data.get("id"):
            return data
        errors = answer.get("errors")
        problem = problem_of(_mapping(errors[0])) if isinstance(errors, list) and errors else ""
        if problem == "resource-not-found":
            raise Failure("not_found", "X has no such post")
        if problem.startswith("not-authorized"):
            raise refused("forbidden", f"X does not show this to the person ({problem})")
        raise Failure("backend_error", "X did not answer with the object asked for")
