# SPDX-License-Identifier: Apache-2.0
"""A small client of Lucca's two APIs. It only ever sends GET to the account (and POST to the token endpoint).

- **The Lucca API** (`/lucca-api/…`): `Authorization: Bearer <token>` and `Api-Version: 2024-11-01` on every call.
  The token comes from the client credentials grant (`POST accounts.world.luccasoftware.com/connect/token`,
  form-encoded, scopes space-separated) and lives 1800 s; it is kept until a minute before then, and fetched again
  once when the API answers 401. Listings take `limit` and `page` (an opaque cursor), and answer
  `{items, links: {next: {cursor} | null}, embedded: {<type>: {<id>: {…}}}}` when asked
  `include=links,embedded`; the client sends the same filters with every page, and stops when `links.next` is null.
  Errors are `application/problem+json`; their `title` and `detail` are kept short, never the body.
- **The legacy Absences API** (`/api/v3/leaves`): `Authorization: lucca application=<key>`. Paged with
  `paging=<offset>,<limit>`; the answer is `{"data": {"items": [...]}}`; the client walks until a short page.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import structlog

from .config import API_VERSION, SCOPES, Settings
from .errors import BackendError, NotFound

log = structlog.get_logger("tranibor_lucca")

PAGE_SIZE = 100
LEGACY_PAGE = 1000
MAX_ROWS = 10_000
MAX_ERROR_TEXT = 200
TOKEN_MARGIN_S = 60


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    text = body.get("title") or body.get("Message") or body.get("detail") or ""
    return str(text)[:MAX_ERROR_TEXT]


class LuccaClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.http = httpx.AsyncClient(
            base_url=settings.url,
            headers={"Accept": "application/json"},
            transport=transport,
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
        )
        self._token: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    async def _bearer(self, *, renew: bool = False) -> str:
        async with self._lock:
            now = time.monotonic()
            if self._token is not None and not renew and now < self._token[1]:
                return self._token[0]
            try:
                response = await self.http.post(
                    self.settings.token_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self.settings.client_id,
                        "client_secret": self.settings.client_secret.get_secret_value(),
                        "scope": " ".join(SCOPES),
                    },
                )
            except httpx.HTTPError as error:
                raise BackendError(
                    0, f"Lucca's token endpoint could not be reached ({type(error).__name__})"
                ) from error
            if response.status_code != 200:
                log.warning("lucca_token_refused", status=response.status_code)
                raise BackendError(
                    response.status_code,
                    "Lucca refused the client application's credentials (client id, secret, or a scope it lacks)",
                )
            body = response.json()
            expires_in = int(body.get("expires_in", 1800))
            self._token = (str(body["access_token"]), now + max(expires_in - TOKEN_MARGIN_S, 0))
            return self._token[0]

    def _raise(self, response: httpx.Response, what: str) -> None:
        detail = _detail(response)
        log.warning("lucca_error", status=response.status_code, api=what)
        if response.status_code == 404:
            raise NotFound(f"not found in Lucca ({what})")
        if response.status_code == 401:
            raise BackendError(401, f"Lucca refused the credentials of the {what}")
        if response.status_code == 403:
            raise BackendError(403, f"the credentials of the {what} lack a scope or a role: {detail}".rstrip(": "))
        raise BackendError(
            response.status_code, f"Lucca answered {response.status_code} ({what}): {detail}".rstrip(": ")
        )

    async def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            loaded = response.json()
        except ValueError as error:
            raise BackendError(response.status_code, "Lucca answered something that is not JSON") from error
        if not isinstance(loaded, dict):
            raise BackendError(response.status_code, "Lucca answered an unexpected document")
        return loaded

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One call to the Lucca API."""
        renewed = False
        while True:
            token = await self._bearer(renew=renewed)
            try:
                response = await self.http.get(
                    path, params=params, headers={"Authorization": f"Bearer {token}", "Api-Version": API_VERSION}
                )
            except httpx.HTTPError as error:
                raise BackendError(0, f"Lucca could not be reached ({type(error).__name__})") from error
            if response.status_code == 401 and not renewed:
                renewed = True
                continue
            if response.status_code >= 400:
                self._raise(response, "Lucca API")
            return await self._json(response)

    async def all(
        self, path: str, params: dict[str, Any] | None = None, *, embedded: bool = False
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
        """Every item of a listing, and the related resources it embeds, by type then id."""
        include = "links,embedded" if embedded else "links"
        query: dict[str, Any] = {**(params or {}), "limit": PAGE_SIZE, "include": include}
        seen: dict[str, dict[str, Any]] = {}
        related: dict[str, dict[str, dict[str, Any]]] = {}
        cursor: str | None = None
        while True:
            body = await self.get(path, {**query, **({"page": cursor} if cursor else {})})
            items = body.get("items")
            if not isinstance(items, list):
                raise BackendError(200, f"GET {path}: no `items` list")
            for item in items:
                if isinstance(item, dict) and "id" in item:
                    seen.setdefault(str(item["id"]), item)
            for kind, by_id in (body.get("embedded") or {}).items():
                if isinstance(by_id, dict):
                    related.setdefault(str(kind), {}).update(
                        {str(k): v for k, v in by_id.items() if isinstance(v, dict)}
                    )
            following = ((body.get("links") or {}).get("next") or {}) if isinstance(body.get("links"), dict) else {}
            cursor = following.get("cursor") if isinstance(following, dict) else None
            if not cursor or not items:
                return list(seen.values()), related
            if len(seen) >= MAX_ROWS:
                # Never answer half of a listing as if it were the whole of it.
                raise BackendError(200, f"GET {path}: more than {MAX_ROWS} rows; narrow the filters")

    async def leaves(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        """Every half-day leave of the legacy Absences API matching `params`, de-duplicated by id."""
        headers = {"Authorization": f"lucca application={self.settings.api_key.get_secret_value()}"}
        seen: dict[str, dict[str, Any]] = {}
        offset = 0
        while True:
            query = {**params, "paging": f"{offset},{LEGACY_PAGE}"}
            try:
                response = await self.http.get("/api/v3/leaves", params=query, headers=headers)
            except httpx.HTTPError as error:
                raise BackendError(0, f"Lucca could not be reached ({type(error).__name__})") from error
            if response.status_code >= 400:
                self._raise(response, "Absences API key")
            data = (await self._json(response)).get("data")
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise BackendError(200, "GET /api/v3/leaves: no `data.items` list")
            for item in items:
                if isinstance(item, dict) and "id" in item:
                    seen.setdefault(str(item["id"]), item)
            if len(items) < LEGACY_PAGE:
                return list(seen.values())
            offset += LEGACY_PAGE
            if offset >= MAX_ROWS:
                raise BackendError(200, f"GET /api/v3/leaves: more than {MAX_ROWS} half-days; narrow the filters")
