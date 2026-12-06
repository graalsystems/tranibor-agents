# SPDX-License-Identifier: Apache-2.0
"""A small client of BoondManager's external REST API (JSON:API envelopes).

Authentication: `X-Jwt-Client-Boondmanager`, an HS256 JWT whose payload is exactly
`{"userToken": …, "clientToken": …}`, signed with the client key (doc.boondmanager.com/api-externe,
"x-JWT-Client"). A missing JWT answers 401; a badly signed one 422 "Signature verification failed".

Listings are paged with `page` (from 1) and `maxResults`; `meta.totals.rows` is the total. The client walks the
pages until it has `rows` items, an empty page, or `MAX_ROWS`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import httpx
import structlog

from .config import Settings
from .errors import BackendError, Conflict, NotFound

log = structlog.get_logger("tranibor_boondmanager")

PAGE_SIZE = 500
MAX_ROWS = 10_000
MAX_ERROR_TEXT = 300
#: Business codes BoondManager documents for a write the records' state forbids.
CONFLICT_CODES = frozenset({"4324"})


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def client_jwt(user_token: str, client_token: str, client_key: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64url(json.dumps({"userToken": user_token, "clientToken": client_token}).encode())
    signature = hmac.new(client_key.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url(signature)}"


def _detail(response: httpx.Response) -> tuple[str, str]:
    """(business code, detail) of a Boond error envelope, or ("", a short text)."""
    try:
        body = response.json()
        first = (body.get("errors") or [{}])[0]
        return str(first.get("code") or ""), str(first.get("detail") or "")[:MAX_ERROR_TEXT]
    except (ValueError, AttributeError, IndexError):
        return "", response.text[:MAX_ERROR_TEXT]


class BoondClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        jwt = client_jwt(
            settings.user_token.get_secret_value(),
            settings.client_token.get_secret_value(),
            settings.client_key.get_secret_value(),
        )
        self.http = httpx.AsyncClient(
            base_url=settings.url,
            headers={"X-Jwt-Client-Boondmanager": jwt, "Accept": "application/json"},
            transport=transport,
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
        )

    async def request(
        self, method: str, path: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            response = await self.http.request(method, path, params=params, json=body)
        except httpx.HTTPError as error:
            raise BackendError(0, f"BoondManager could not be reached ({type(error).__name__})") from error
        if response.status_code == 404:
            raise NotFound(f"{method} {path}: not found in BoondManager")
        if response.status_code >= 400:
            code, detail = _detail(response)
            log.warning("boond_error", status=response.status_code, code=code, path=path)
            if response.status_code == 422 and code in CONFLICT_CODES:
                raise Conflict(detail or f"BoondManager refused ({code})")
            if response.status_code in (401, 403):
                raise BackendError(response.status_code, "BoondManager refused the API user's credentials or rights")
            raise BackendError(response.status_code, f"BoondManager answered {response.status_code}: {detail}")
        if not response.content:
            return {}
        try:
            loaded = response.json()
        except ValueError as error:
            raise BackendError(response.status_code, "BoondManager answered something that is not JSON") from error
        if not isinstance(loaded, dict):
            raise BackendError(response.status_code, "BoondManager answered an unexpected document")
        return loaded

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.request("GET", path, params)

    async def item(self, path: str) -> dict[str, Any]:
        data = (await self.get(path)).get("data")
        if not isinstance(data, dict):
            raise BackendError(200, f"GET {path}: no `data` object")
        return data

    async def all(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Every item of a listing, page by page, de-duplicated by id."""
        seen: dict[str, dict[str, Any]] = {}
        page = 1
        while True:
            body = await self.get(path, {**(params or {}), "page": page, "maxResults": PAGE_SIZE})
            data = body.get("data")
            rows = data if isinstance(data, list) else []
            for row in rows:
                if isinstance(row, dict) and "id" in row:
                    seen.setdefault(str(row["id"]), row)
            total = ((body.get("meta") or {}).get("totals") or {}).get("rows")
            done = not rows or (isinstance(total, int) and len(seen) >= total) or len(rows) < PAGE_SIZE
            if done or len(seen) >= MAX_ROWS:
                if isinstance(total, int) and len(seen) < min(total, MAX_ROWS):
                    # A walk that ends short of what was announced is not a listing: never answer half of one.
                    log.warning("short_walk", path=path, received=len(seen), announced=total)
                    raise BackendError(200, f"GET {path}: {len(seen)} rows received of {total} announced")
                return list(seen.values())
            page += 1
