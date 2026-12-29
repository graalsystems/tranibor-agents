# SPDX-License-Identifier: Apache-2.0
"""The YouTube Data API v3, as the person the call is made for.

Every request carries the person's own token and nothing else. What each status means for the caller:

- 401: the token is no longer good (`identity_unavailable`: they reconnect their account), or the Google account has
  no channel (`refused: no_channel`);
- 403 with a quota reason, and 429: `rate_limited`, never retried here; any other 403: `refused: forbidden`;
- 404 and 410: `not_found`; 409: `conflict`;
- anything else from 400 to 499: `refused: rejected`, with YouTube's reason, never its body;
- 500 and more, or no answer: `backend_error`.

A video is sent by the resumable protocol: a first request gives an address, the bytes go there. When the answer to the
bytes is lost, the address says what arrived, so the rest is sent and never a second video.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import API_URL, UPLOAD_HOSTS
from .errors import Failure, refused

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
UPLOAD_TIMEOUT = httpx.Timeout(120.0, connect=5.0)
#: How often the bytes of one video are taken up again after an answer was lost.
UPLOAD_TRIES = 4
QUOTA = frozenset(
    {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded", "uploadLimitExceeded"}
)
_RANGE = re.compile(r"^bytes=0-(\d+)$")

Sleep = Callable[[float], Awaitable[None]]


def _reason(response: httpx.Response) -> str:
    """Google's own word for the refusal (`quotaExceeded`), never the message, which may quote the request."""
    try:
        found = response.json()["error"]["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""
    return found if isinstance(found, str) and re.fullmatch(r"[A-Za-z]{1,60}", found) else ""


def _checked(response: httpx.Response) -> httpx.Response:
    status = response.status_code
    if status < 400:
        return response
    reason = _reason(response)
    detail = f" ({reason})" if reason else ""
    if reason == "youtubeSignupRequired":
        raise refused("no_channel", "this Google account has no YouTube channel: create one, then connect again")
    if status == 401:
        raise Failure(
            "identity_unavailable",
            "YouTube refused the person's token: they reconnect their YouTube account in Tranibor",
            status,
        )
    if status == 429 or reason in QUOTA:
        raise Failure("rate_limited", f"YouTube asked to wait{detail}: try again later, not at once", status)
    if status == 403:
        raise refused("forbidden", f"YouTube refused this for the person or the application{detail}")
    if status in (404, 410):
        raise Failure("not_found", f"YouTube has no such object{detail}", status)
    if status == 409:
        raise Failure("conflict", f"YouTube refused it as a conflict{detail}", status)
    if status < 500:
        raise refused("rejected", f"YouTube rejected the request with {status}{detail}")
    raise Failure("backend_error", f"YouTube answered {status}", status)


def _object(response: httpx.Response) -> dict[str, Any]:
    try:
        answer = response.json()
    except ValueError:
        raise Failure("backend_error", "YouTube answered something that is not JSON") from None
    if not isinstance(answer, dict):
        raise Failure("backend_error", "YouTube answered something that is not an object")
    return answer


class YouTube:
    """One process's client of YouTube; the token is the call's, never kept."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, sleep: Sleep = asyncio.sleep) -> None:
        self.transport = transport
        self.sleep = sleep

    async def _send(self, method: str, url: str, within: httpx.Timeout, **more: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=within) as http:
                return await http.request(method, url, **more)
        except httpx.HTTPError:
            raise Failure("backend_error", "YouTube could not be reached") from None

    async def list(self, token: str, resource: str, **query: str) -> dict[str, Any]:
        response = await self._send(
            "GET", f"{API_URL}/youtube/v3/{resource}", TIMEOUT, params=query, headers=_bearer(token)
        )
        return _object(_checked(response))

    async def delete_video(self, token: str, video_id: str) -> None:
        url = f"{API_URL}/youtube/v3/videos"
        _checked(await self._send("DELETE", url, TIMEOUT, params={"id": video_id}, headers=_bearer(token)))

    async def insert_video(self, token: str, resource: dict[str, Any], content: bytes) -> dict[str, Any]:
        """Creates the video from its description and its bytes, and answers it as YouTube made it."""
        started = _checked(
            await self._send(
                "POST",
                f"{API_URL}/upload/youtube/v3/videos",
                TIMEOUT,
                params={"uploadType": "resumable", "part": ",".join(resource)},
                headers={
                    **_bearer(token),
                    "X-Upload-Content-Length": str(len(content)),
                    "X-Upload-Content-Type": "video/mp4",
                },
                json=resource,
            )
        )
        address = started.headers.get("location", "")
        parts = urlsplit(address)
        if parts.scheme != "https" or parts.netloc not in UPLOAD_HOSTS:
            raise Failure("backend_error", "YouTube gave no address of its own for the video: it was not sent")
        return await self._send_bytes(token, address, content)

    async def _send_bytes(self, token: str, address: str, content: bytes) -> dict[str, Any]:
        total, first = len(content), 0
        for attempt in range(UPLOAD_TRIES):
            if attempt:
                await self.sleep(2.0**attempt)
                arrived = await self._arrived(token, address, total)
                if isinstance(arrived, dict):
                    return arrived
                if arrived is None:
                    continue
                first = arrived
            headers = {**_bearer(token), "Content-Type": "video/mp4"}
            if first:
                headers["Content-Range"] = f"bytes {first}-{total - 1}/{total}"
            try:
                response = await self._send("PUT", address, UPLOAD_TIMEOUT, headers=headers, content=content[first:])
            except Failure:
                continue  # the answer is lost: the address says what arrived
            if response.status_code in (200, 201):
                return _object(response)
            if response.status_code == 308 or response.status_code >= 500:
                continue
            _checked(response)
            raise Failure("backend_error", f"YouTube answered {response.status_code} to the video")
        raise Failure(
            "backend_error",
            "YouTube did not confirm the video: look at the channel in YouTube Studio before publishing it again",
        )

    async def _arrived(self, token: str, address: str, total: int) -> dict[str, Any] | int | None:
        """The video when YouTube has it whole, else how many bytes it holds; None when it does not say."""
        headers = {**_bearer(token), "Content-Range": f"bytes */{total}"}
        try:
            response = await self._send("PUT", address, TIMEOUT, headers=headers)
        except Failure:
            return None
        if response.status_code in (200, 201):
            return _object(response)
        if response.status_code == 308:
            held = _RANGE.match(response.headers.get("range", ""))
            return int(held.group(1)) + 1 if held else 0
        if response.status_code >= 500:
            return None
        _checked(response)
        return None


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}
