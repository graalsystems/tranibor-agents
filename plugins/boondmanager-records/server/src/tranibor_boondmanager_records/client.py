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
from typing import Any

import httpx

from .counter import CallCounter
from .errors import BackendError, Forbidden, NotFound, RateLimited, Refused, Unanswered
from .member import current_token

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
            detail = str(first.get("detail") or first.get("title") or first)[:300]
            return f"{detail} ({named})" if named else detail
    except (ValueError, AttributeError):
        pass
    return response.text[:200]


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
        missing_is: str | None = None,
    ) -> dict[str, Any]:
        """One counted call. `missing_is` names what a 404 means for the caller (`NotFound`), else it is an error."""
        # The member's own token signs the call (core ADR 0278): none, and nothing is counted or sent.
        token = current_token()
        jwt = build_client_jwt(token, self._client_token, self._client_key)
        self.counter.reserve(caller())
        try:
            response = await self._http.request(
                method,
                path,
                params=params,
                json=json_body,
                headers={JWT_HEADER_NAME: jwt, "Accept": "application/json"},
                follow_redirects=False,
            )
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
        if status in (204, 205) or not response.content:
            return {}
        try:
            body = response.json()
        except ValueError as error:
            raise BackendError(f"BoondManager answered a body that is not JSON on {method} {path}") from error
        return body if isinstance(body, dict) else {}

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, missing_is: str | None = None
    ) -> dict[str, Any]:
        return await self.request("GET", path, params=params, missing_is=missing_is)
