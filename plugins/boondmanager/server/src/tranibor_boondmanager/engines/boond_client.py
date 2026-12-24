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

from ..counter import CallCounter
from ..errors import BackendError, Forbidden, NotFound, RateLimited
from ..member import current_token

JWT_HEADER_NAME = "X-Jwt-Client-Boondmanager"
#: BoondManager's page ceiling; above it the vendor silently falls back to its default size (30 rows).
PAGE_SIZE = 500
#: A guard against a walk that never ends (an API always answering a full page).
MAX_PAGES = 200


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
            return str(errors[0].get("detail") or errors[0].get("title") or errors[0])[:300]
    except (ValueError, AttributeError):
        pass
    return response.text[:200]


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

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        missing_is: str | None = None,
        form: dict[str, str] | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
    ) -> dict[str, Any]:
        """One counted call. `missing_is` names what a 404 means for the caller (`NotFound`), else it is an error.
        `form` and `files` send a multipart/form-data body instead of JSON (a document upload)."""
        # The member's own token signs the call (core ADR 0278): none, and nothing is counted or sent.
        token = current_token()
        jwt = build_client_jwt(token, self._client_token, self._client_key)
        self.counter.reserve(hashlib.sha256(token.encode()).hexdigest()[:16])
        try:
            response = await self._http.request(
                method,
                path,
                params=params,
                json=json_body,
                data=form,
                files=files,
                headers={JWT_HEADER_NAME: jwt, "Accept": "application/json"},
                follow_redirects=False,
            )
        except httpx.TimeoutException as error:
            raise BackendError(f"BoondManager did not answer {method} {path} in time") from error
        except httpx.HTTPError as error:
            raise BackendError(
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

    async def walk(
        self, path: str, params: dict[str, Any] | None = None, *, missing_is: str | None = None
    ) -> list[dict[str, Any]]:
        """Every item of a search: `maxResults` 500, `page` from 1, until `meta.totals.rows` items are read.

        `missing_is` names what a 404 means (`NotFound`), as for `get`; without it a 404 is an error."""
        items: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            body = await self.get(
                path, {**(params or {}), "maxResults": PAGE_SIZE, "page": page}, missing_is=missing_is
            )
            data = body.get("data") or []
            known = {str(i.get("id")) for i in items}
            items.extend(i for i in data if str(i.get("id")) not in known)  # a drifting walk repeats a row
            total = ((body.get("meta") or {}).get("totals") or {}).get("rows")
            if (
                not data
                or (isinstance(total, int) and len(items) >= total)
                or (len(data) < PAGE_SIZE and total is None)
            ):
                return items
        raise BackendError(f"{path}: the walk did not end after {MAX_PAGES} pages")
