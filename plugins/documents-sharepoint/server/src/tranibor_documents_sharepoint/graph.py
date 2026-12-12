# SPDX-License-Identifier: Apache-2.0
"""A thin client of Microsoft Graph, called with the person's token for one call.

The token is sent to `GRAPH_URL` only: a next page (`@odata.nextLink`) outside it is refused, so a
response can never steer the person's token to another host. The HTTP client never follows a redirect.
The one redirect that is taken is taken by hand, in `download`: Graph answers a file's `/content` with a 302 to a
pre-authenticated address on the tenant's own SharePoint or OneDrive host, and that address is fetched only when
its host is one the administrator set (`download_hosts`, an exact match), **without** the person's token (the
address carries its own authorisation, and a bearer sent there would be a credential handed to a host that Graph
chose), for one hop at most, under a size cap and a deadline. Nothing is cached or stored, and neither the token,
a download address (it is a capability) nor a response body is ever logged or put in an error.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Collection, Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import GRAPH_URL
from .errors import Failure

TIMEOUT_S = 20.0
#: A whole download, the redirect and the body together: a connection that trickles is cut here.
DOWNLOAD_DEADLINE_S = 60.0
REDIRECTS = (301, 302, 303, 307, 308)
MAX_LOCATION = 4096
_UNSAFE_LOCATION = re.compile(r"[\s\\\x00-\x1f\x7f-\x9f]")
#: What the settings are called in the administrator's console, for the messages.
HOST_SETTINGS = "`sharepoint_url` or `onedrive_url`"
_REFUSED = "Microsoft Graph redirected the download to an address this server refuses"


class Graph:
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str = GRAPH_URL,
        download_hosts: Collection[str] = (),
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        #: The hosts a download may be fetched from, lower case; empty: no download at all.
        self.download_hosts = frozenset(h.lower() for h in download_hosts)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT_S, follow_redirects=False)

    async def get(
        self, token: str, path: str, params: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None
    ) -> dict[str, Any]:
        async with self._client() as client:
            return await self._send(client, "GET", token, f"{self.base_url}{path}", params, headers, None)

    async def post(self, token: str, path: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """A POST of JSON (Graph's search is one): the JSON answer."""
        async with self._client() as client:
            return await self._send(client, "POST", token, f"{self.base_url}{path}", None, None, body)

    async def download(self, token: str, path: str, max_bytes: int) -> bytes:
        """The bytes of a file: `GET <graph><path>` with the person's token, then the redirect it answers, read by
        hand and fetched without the token. See the module's docstring for what is promised; `too_large` over
        `max_bytes`."""
        if not self.download_hosts:
            raise Failure("unsupported_format", "no SharePoint or OneDrive host is set on this connector")
        try:
            async with asyncio.timeout(DOWNLOAD_DEADLINE_S):
                async with self._client() as client:
                    sent = {"Authorization": f"Bearer {token}", "Accept": "*/*", "Accept-Encoding": "identity"}
                    status, location, body = await self._fetch(client, f"{self.base_url}{path}", sent, max_bytes)
                    if body is not None:
                        return body
                    target = self.checked_location(location)
                # A client of its own: none of the first hop's credential or cookies can go with the second.
                async with self._client() as client:
                    anonymous = {"Accept": "*/*", "Accept-Encoding": "identity"}
                    status, location, body = await self._fetch(client, target, anonymous, max_bytes, graph=False)
                    if body is None:
                        raise Failure("upstream_error", f"the download address redirected again ({status}): refused")
                    return body
        except TimeoutError:
            raise Failure("upstream_error", "the download did not finish in time") from None
        except httpx.HTTPError as error:
            raise Failure("upstream_error", f"the file could not be downloaded ({type(error).__name__})") from None

    def checked_location(self, location: str | None) -> httpx.URL:
        """The redirect's address when its host is one the administrator set; `upstream_error` for any other. The
        standard library's and httpx's readings of it must agree on the host, so that no spelling gets one host
        past this check and sends the request to another."""
        if not location or len(location) > MAX_LOCATION or _UNSAFE_LOCATION.search(location):
            raise Failure("upstream_error", _REFUSED)
        try:
            parts, target = urlsplit(location), httpx.URL(location)
            port = parts.port
        except (ValueError, httpx.InvalidURL):
            raise Failure("upstream_error", _REFUSED) from None
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or target.scheme != "https"
            or parts.username is not None
            or parts.password is not None
            or port not in (None, 443)
            or target.host.lower() != host
        ):
            raise Failure("upstream_error", _REFUSED)
        if host not in self.download_hosts:
            raise Failure(
                "upstream_error",
                f"Microsoft Graph redirected the download to {host}, which is not a host set on this connector "
                f"({HOST_SETTINGS}): refused, and nothing was sent there. An administrator can add it",
            )
        return target

    async def _fetch(
        self,
        client: httpx.AsyncClient,
        url: str | httpx.URL,
        headers: Mapping[str, str],
        max_bytes: int,
        *,
        graph: bool = True,
    ) -> tuple[int, str | None, bytes | None]:
        """One GET, streamed: `(status, Location, None)` for a redirect, `(200, None, body)` for the file, a typed
        failure for anything else, and `too_large` as soon as more than `max_bytes` is announced or has arrived."""
        async with client.stream("GET", url, headers=headers) as response:
            status = response.status_code
            if status in REDIRECTS:
                return status, response.headers.get("location"), None
            if status != 200:
                if not graph:
                    raise Failure("upstream_error", f"the download address answered {status}", status)
                small = b"".join([chunk async for chunk in _first(response, 65536)])
                raise _failure(httpx.Response(status, headers=response.headers, content=small))
            announced = response.headers.get("content-length", "")
            if announced.isdigit() and int(announced) > max_bytes:
                raise Failure("too_large", f"the file is {announced} bytes; this server reads at most {max_bytes}")
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise Failure("too_large", f"the file is over {max_bytes} bytes, the most this server reads")
                chunks.append(chunk)
            return status, None, b"".join(chunks)

    async def pages(
        self,
        token: str,
        path: str,
        params: Mapping[str, str],
        *,
        max_pages: int,
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """The `value` of each page, at most `max_pages` of them, following `@odata.nextLink` within Graph."""
        async with self._client() as client:
            url: str | None = f"{self.base_url}{path}"
            query: Mapping[str, str] | None = params
            for _ in range(max_pages):
                assert url is not None
                body = await self._send(client, "GET", token, url, query, None, None)
                value = body.get("value")
                yield [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
                url, query = body.get("@odata.nextLink"), None
                if not isinstance(url, str) or not url:
                    return
                if not url.startswith(self.base_url + "/"):
                    raise Failure("upstream_error", "Microsoft Graph named a next page outside Graph: refused")

    async def _send(
        self,
        client: httpx.AsyncClient,
        method: str,
        token: str,
        url: str,
        params: Mapping[str, str] | None,
        headers: Mapping[str, str] | None,
        body: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        sent = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})}
        try:
            response = await client.request(method, url, params=params, headers=sent, json=body)
        except httpx.HTTPError as error:
            raise Failure("upstream_error", f"Microsoft Graph could not be reached ({type(error).__name__})") from None
        if response.status_code == 200:
            try:
                answer = response.json()
            except ValueError:
                raise Failure("upstream_error", "Microsoft Graph answered something that is not JSON", 200) from None
            if not isinstance(answer, dict):
                raise Failure("upstream_error", "Microsoft Graph answered an unexpected shape", 200)
            return answer
        raise _failure(response)


async def _first(response: httpx.Response, limit: int) -> AsyncIterator[bytes]:
    """At most `limit` bytes of a body (an error's, which is read for its code only)."""
    seen = 0
    async for chunk in response.aiter_bytes():
        yield chunk[: limit - seen]
        seen += len(chunk)
        if seen >= limit:
            return


def _graph_code(response: httpx.Response) -> str:
    """Graph's own error code (`ErrorAccessDenied`…), never its message, which may quote data."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return "unknown"
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and code.isascii() and len(code) <= 80 else "unknown"


def _failure(response: httpx.Response) -> Failure:
    status, code = response.status_code, _graph_code(response)
    if status == 401:
        return Failure(
            "identity_unavailable",
            f"Microsoft Graph refused the person's token ({code}): they may need to connect their account again",
            status,
        )
    if status == 403:
        return Failure(
            "forbidden",
            f"Microsoft Graph refused the person ({code}): the permission may not be granted to the application, "
            "or they may not see this",
            status,
        )
    if status in (404, 410):
        return Failure(
            "not_found", f"Microsoft Graph found nothing there ({code}), or the person may not see it", status
        )
    if status in (400, 413, 422) and code != "unknown":
        return Failure("invalid_arguments", f"Microsoft Graph refused the request ({code})", status)
    if status == 429:
        retry = response.headers.get("Retry-After", "")
        after = f", retry after {retry} s" if retry.isdigit() else ""
        return Failure("rate_limited", f"Microsoft Graph throttled the call ({code}){after}", status)
    return Failure("upstream_error", f"Microsoft Graph answered {status} ({code})", status)
