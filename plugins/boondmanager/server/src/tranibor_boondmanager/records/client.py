# SPDX-License-Identifier: Apache-2.0
"""The one door to BoondManager's REST API: authentication, the call counter, and the typed failures.

Every request is signed with the calling member's own API user token (`member.current_token()`, never an
organisation-level one) and counted by `CallCounter.reserve()` BEFORE it is sent: a spent budget raises
`RateLimited` and nothing leaves. There is no retry of any kind (a retry is a second call against the daily
budget, and a write must never be replayed blindly): a failure is the answer. Redirects are not followed.
A token is never written in a message.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any
from urllib.parse import unquote

import httpx

from ..counter import CallCounter
from ..errors import BackendError, Forbidden, NotFound, RateLimited, Refused, Unanswered
from ..member import current_token
from .values import mask

JWT_HEADER_NAME = "X-Jwt-Client-Boondmanager"


def _b64url(raw: bytes) -> str:
    """Unpadded base64url; a trailing `=` would make verification fail."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def build_client_jwt(user_token: str, client_token: str, client_key: str) -> str:
    """The HS256 JWT expected in `X-Jwt-Client-Boondmanager`.

    The payload is exactly `{"userToken", "clientToken"}`: no iat, exp or iss. A static credential."""
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64url(json.dumps({"userToken": user_token, "clientToken": client_token}).encode())
    signature = _b64url(hmac.new(client_key.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def _error_detail(response: httpx.Response) -> str:
    """`errors[0].detail` of a BoondManager error envelope, else a short slice of the body."""
    try:
        errors = response.json().get("errors") or []
        if errors:
            first = errors[0]
            named = (first.get("source") or {}).get("parameter") or (first.get("source") or {}).get("pointer")
            detail = str(first.get("detail") or first.get("title") or first)
            return mask(f"{detail} ({named})" if named else detail)[:300]
    except (ValueError, AttributeError):
        pass
    return mask(response.text[:2000])[:200]


def caller() -> str:
    """Who the calls of this moment are counted for: a digest of the member's token, never the token."""
    return hashlib.sha256(current_token().encode()).hexdigest()[:16]


class BoondClient:
    def __init__(
        self,
        base_url: str,
        client_token: str,
        client_key: str,
        counter: CallCounter,
        *,
        http: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.counter = counter
        self._client_token = client_token
        self._client_key = client_key
        self._owns = http is None
        self._http = http or httpx.AsyncClient(base_url=base_url, timeout=timeout, follow_redirects=False)

    async def aclose(self) -> None:
        if self._owns:
            await self._http.aclose()

    def require_member(self) -> None:
        """`NotLinked` when this call carries no member's token, for an answer that sends nothing."""
        current_token()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        form: dict[str, str] | None = None,
        file: tuple[str, bytes, str] | None = None,
        missing_is: str | None = None,
    ) -> dict[str, Any]:
        """One counted call. `missing_is` names what a 404 means for the caller (`NotFound`), else it is an error.
        `form` and `file` (its name, bytes and media type) send a multipart body: a document."""
        response, content = await self._answered(
            method,
            path,
            missing_is=missing_is,
            params=params,
            json=json_body,
            data=form,
            files=None if file is None else {"file": file},
        )
        if response.status_code in (204, 205) or not content:
            return {}
        try:
            body = response.json()
        except ValueError as error:
            raise BackendError(f"BoondManager answered a body that is not JSON on {method} {path}") from error
        return body if isinstance(body, dict) else {}

    async def download(self, path: str, *, missing_is: str, most: int) -> tuple[bytes, str, str]:
        """A file: its bytes, its media type and its name. One of more than `most` bytes is refused."""
        response, content = await self._answered("GET", path, missing_is=missing_is, most=most)
        media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        disposition = response.headers.get("content-disposition", "")
        if media == "text/html" and "attachment" not in disposition:
            raise NotFound(f"{missing_is} does not exist")  # BoondManager answers its home page, not a 404
        named = re.search(r"""filename="?([^";]+)""", disposition)
        return content, media, unquote(named.group(1)) if named else ""

    async def _answered(
        self, method: str, path: str, *, missing_is: str | None, most: int | None = None, **sent: Any
    ) -> tuple[httpx.Response, bytes]:
        """The response and its body, read no further than `most` bytes."""
        # The member's own token signs the call (core ADR 0278): none, and nothing is counted or sent.
        token = current_token()
        jwt = build_client_jwt(token, self._client_token, self._client_key)
        self.counter.reserve(caller())
        try:
            async with self._http.stream(
                method,
                path,
                **sent,
                headers={JWT_HEADER_NAME: jwt, "Accept": "application/json" if most is None else "*/*"},
                follow_redirects=False,
            ) as response:
                if most is None or response.status_code >= 300:
                    content = await response.aread()
                else:
                    held = bytearray()
                    async for chunk in response.aiter_bytes():
                        held += chunk
                        if len(held) > most:
                            raise Refused(f"{missing_is} is over {most // 1_000_000} MB: open it in BoondManager")
                    content = bytes(held)
        except httpx.TimeoutException as error:
            raise Unanswered(f"BoondManager did not answer {method} {path} in time") from error
        except httpx.HTTPError as error:
            raise Unanswered(
                f"BoondManager could not be reached for {method} {path} ({type(error).__name__})"
            ) from error
        status = response.status_code
        if status == 429:
            raise RateLimited(
                f"BoondManager answered 429 on {method} {path}; nothing was written by this call; retry later"
            )
        if status == 404 and missing_is is not None:
            raise NotFound(f"{missing_is} does not exist")
        if status in (401, 403):
            refusal = Forbidden if status == 403 else BackendError
            raise refusal(
                f"BoondManager refused the call ({status}) on {method} {path}: the API user's rights or credentials"
            )
        if status == 422 and method != "GET":
            raise Refused(f"BoondManager refused the {method} on {path}: {_error_detail(response)}")
        if status >= 300:  # a redirect is never followed, and is not an answer
            raise BackendError(f"BoondManager answered {status} on {method} {path}: {_error_detail(response)}")
        return response, content

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, missing_is: str | None = None
    ) -> dict[str, Any]:
        return await self.request("GET", path, params=params, missing_is=missing_is)
