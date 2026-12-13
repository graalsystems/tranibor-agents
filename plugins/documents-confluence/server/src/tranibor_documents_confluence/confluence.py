# SPDX-License-Identifier: Apache-2.0
"""A thin client of Confluence Cloud's REST APIs, called with the person's own credentials for one call.

The credentials (HTTP Basic, the person's email and API token) are sent to the configured site's host only: the
client's base address is fixed at start-up (`config.site_url`, an `atlassian.net` address), every request is built
from it, and no redirect is followed, so an answer can never steer them to another host. Nothing is cached or
stored, and neither the credentials, a response body nor what was asked is ever logged or put in an error: only
Confluence's status, and its short error code when it gives one.

A throttled call (429) is retried **once**, after the `Retry-After` the site names, when it is short enough to wait
for in a tool call; a second 429, or a longer wait, is `rate_limited` and says when to try again.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx

from .errors import Failure
from .member import WHERE, Credentials

TIMEOUT_S = 20.0
#: What this server reads of one answer: a page body is read whole, and a bigger one is `too_large`.
MAX_ANSWER_BYTES = 12 * 1024 * 1024
#: The longest `Retry-After` waited for, once, inside a call; a longer one is reported, not waited for.
MAX_RETRY_WAIT_S = 10.0
_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,60}$")

Sleep = Callable[[float], Awaitable[None]]


class Confluence:
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str = "https://example.atlassian.net/wiki",
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.sleep = sleep

    @property
    def site(self) -> str:
        """`https://<site>.atlassian.net`, where the `/wiki` of a link is relative to."""
        return self.base_url.removesuffix("/wiki")

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT_S, follow_redirects=False)

    async def get(self, who: Credentials, path: str, params: Mapping[str, str] | None = None) -> dict[str, Any]:
        """`GET <site>/wiki<path>` as `who`: the JSON object answered, or a typed failure."""
        headers = {"Authorization": who.authorization(), "Accept": "application/json"}
        url = f"{self.base_url}{path}"
        async with self._client() as client:
            for attempt in (1, 2):
                try:
                    status, answer, retry = await self._once(client, url, params, headers)
                except httpx.HTTPError as error:
                    raise Failure(
                        "upstream_error", f"Confluence could not be reached ({type(error).__name__})"
                    ) from None
                if status != 429 or attempt == 2 or retry is None or retry > MAX_RETRY_WAIT_S:
                    break
                await self.sleep(retry)
        return _answer(status, answer, retry)

    async def _once(
        self, client: httpx.AsyncClient, url: str, params: Mapping[str, str] | None, headers: Mapping[str, str]
    ) -> tuple[int, bytes, float | None]:
        async with client.stream("GET", url, params=params, headers=headers) as response:
            announced = response.headers.get("content-length", "")
            if announced.isdigit() and int(announced) > MAX_ANSWER_BYTES:
                raise Failure(
                    "too_large", f"Confluence answered {announced} bytes; this server reads at most {MAX_ANSWER_BYTES}"
                )
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_ANSWER_BYTES:
                    raise Failure(
                        "too_large",
                        f"Confluence answered more than {MAX_ANSWER_BYTES} bytes, the most this server reads",
                    )
            retry = response.headers.get("Retry-After", "")
            return response.status_code, bytes(body), float(retry) if retry.isdigit() else None


def _answer(status: int, body: bytes, retry: float | None) -> dict[str, Any]:
    if status == 200:
        try:
            answer = json.loads(body)
        except ValueError:
            raise Failure("upstream_error", "Confluence answered something that is not JSON", 200) from None
        if not isinstance(answer, dict):
            raise Failure("upstream_error", "Confluence answered an unexpected shape", 200)
        return answer
    raise _failure(status, body, retry)


def _code(body: bytes) -> str:
    """Confluence's own short error code (v2: `errors[0].code`), never its message, which may quote data."""
    try:
        found = json.loads(body)
    except ValueError:
        return ""
    errors = found.get("errors") if isinstance(found, dict) else None
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    code = first.get("code")
    return code if isinstance(code, str) and _CODE.fullmatch(code) else ""


def _failure(status: int, body: bytes, retry: float | None) -> Failure:
    code = _code(body)
    said = f" ({status}{', ' + code if code else ''})"
    if status == 401:
        return Failure(
            "identity_unavailable",
            f"Confluence refused the person's credentials{said}: the API token may be mistyped, expired or revoked, "
            f"or the email is not the one of its account. To fix it, {WHERE}",
            status,
        )
    if status == 403:
        return Failure(
            "forbidden",
            f"Confluence refused the person{said}: their account may be deactivated, or their token may lack "
            f"access. If their credentials changed, {WHERE}",
            status,
        )
    if status in (404, 410):
        return Failure("not_found", f"Confluence found nothing there{said}, or the person may not see it", status)
    if status in (400, 413, 422):
        return Failure("invalid_arguments", f"Confluence refused the request{said}", status)
    if status == 429:
        after = f", retry after {int(retry)} s" if retry is not None else ""
        return Failure("rate_limited", f"Confluence throttled the calls{said}{after}", status)
    return Failure("upstream_error", f"Confluence answered{said}", status)
