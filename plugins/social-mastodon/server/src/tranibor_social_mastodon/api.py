# SPDX-License-Identifier: Apache-2.0
"""Mastodon's REST API, as the member the call is made for.

Every request carries the member's own access token and nothing else, to the configured instance only. What each
status means for the caller:

- 401: the token is no longer good (`identity_unavailable`: the member creates a new one);
- 403: `refused: forbidden` (a scope the token lacks, or the instance's own rule);
- 404 and 410: `not_found`; 422: `refused: rejected` (the instance refused the status);
- 429: `rate_limited`, never retried here;
- anything else from 400 to 499: `refused: rejected`, never with the instance's body;
- 500 and more, or no answer: `backend_error`.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any

import httpx

from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
#: A Mastodon id: a number written as text.
STATUS_ID = re.compile(r"^[0-9]{1,30}$")


class Mastodon:
    def __init__(self, instance_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.instance_url = instance_url
        self.transport = transport

    async def request(
        self,
        token: str,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        sent = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})}
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
                response = await http.request(method, f"{self.instance_url}{path}", json=body, headers=sent)
        except httpx.HTTPError:
            raise Failure("backend_error", "the Mastodon instance could not be reached") from None
        status = response.status_code
        if status >= 400:
            if status == 401:
                raise Failure(
                    "identity_unavailable",
                    "the Mastodon instance refused the member's access token: they create a new one and type it in "
                    "My account",
                    status,
                )
            if status == 403:
                raise refused(
                    "forbidden", "the Mastodon instance refused this for the member (a scope the token lacks?)"
                )
            if status in (404, 410):
                raise Failure("not_found", "the Mastodon instance has no such status", status)
            if status == 429:
                raise Failure(
                    "rate_limited", "the Mastodon instance asked to wait: try again later, not at once", status
                )
            if status < 500:
                raise refused("rejected", f"the Mastodon instance rejected the request with {status}")
            raise Failure("backend_error", f"the Mastodon instance answered {status}", status)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            raise Failure("backend_error", "the Mastodon instance answered something that is not JSON") from None


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "p":
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(content: str) -> str:
    """A status's HTML as people read it: paragraphs and line breaks kept, every tag dropped."""
    parser = _Text()
    parser.feed(content or "")
    parser.close()
    return html.unescape("".join(parser.parts)).strip()
