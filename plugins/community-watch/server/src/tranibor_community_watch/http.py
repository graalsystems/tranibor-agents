# SPDX-License-Identifier: Apache-2.0
"""One GET (or GitHub's GraphQL POST) to a public source, its failure typed.

- 404 and 410: `not_found`;
- 429, or GitHub's 403 with no call left (`x-ratelimit-remaining: 0`) or a secondary limit: `rate_limited`, never
  retried here;
- any other 400 to 499: `refused: rejected`, with the status only, never the body;
- 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

from typing import Any

import httpx

from .config import USER_AGENT
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class Http:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    async def call(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as client:
                response = await client.request(
                    method, url, params=params, json=body, headers={"User-Agent": USER_AGENT, **(headers or {})}
                )
        except httpx.HTTPError:
            raise Failure("backend_error", f"{httpx.URL(url).host} could not be reached") from None
        status = response.status_code
        host = httpx.URL(url).host
        if status < 400:
            try:
                return response.json()
            except ValueError:
                raise Failure("backend_error", f"{host} answered something that is not JSON") from None
        if status in (404, 410):
            raise Failure("not_found", f"{host} has no such item", status)
        limited = status == 429 or (
            status == 403
            and (response.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in response.text.lower())
        )
        if limited:
            raise Failure("rate_limited", f"{host} asked to wait: the watch is incomplete, try later", status)
        if status < 500:
            raise refused("rejected", f"{host} rejected the request with {status}")
        raise Failure("backend_error", f"{host} answered {status}", status)
