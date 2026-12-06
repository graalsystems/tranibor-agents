# SPDX-License-Identifier: Apache-2.0
"""A small client of Pennylane's Company API v2. It only ever sends GET.

Authentication: `Authorization: Bearer <company token>`. 401 is a missing, invalid or expired token (the three are
indistinguishable); 403 a token without the scope, whose message names the scope.

Listings are cursor-paged: `{"items": [...], "has_more": bool, "next_cursor": str | null}`, `limit` 1 to 100. The
cursor does **not** carry the filters ("Use Cursor-Based Pagination"): the client sends the same `filter` and `sort`
with every page, or pages 2+ would come back unfiltered.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import structlog

from .config import Settings
from .errors import BackendError, NotFound

log = structlog.get_logger("tranibor_pennylane")

PAGE_SIZE = 100
MAX_ROWS = 10_000
MAX_ERROR_TEXT = 300


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
        text = body.get("error") or body.get("message") or ""
        return str(text)[:MAX_ERROR_TEXT]
    except (ValueError, AttributeError):
        return response.text[:MAX_ERROR_TEXT]


def condition(field: str, operator: str, value: Any) -> dict[str, Any]:
    return {"field": field, "operator": operator, "value": value}


class PennylaneClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = httpx.AsyncClient(
            base_url=settings.url,
            headers={"Authorization": f"Bearer {settings.api_token.get_secret_value()}", "Accept": "application/json"},
            transport=transport,
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
        )

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = await self.http.get(path, params=params)
        except httpx.HTTPError as error:
            raise BackendError(0, f"Pennylane could not be reached ({type(error).__name__})") from error
        if response.status_code == 404:
            raise NotFound(f"GET {path}: not found in Pennylane")
        if response.status_code >= 400:
            detail = _detail(response)
            log.warning("pennylane_error", status=response.status_code, path=path)
            if response.status_code == 401:
                raise BackendError(401, "Pennylane refused the token (missing, invalid or expired)")
            if response.status_code == 403:
                raise BackendError(403, f"the token lacks a scope: {detail}")
            raise BackendError(response.status_code, f"Pennylane answered {response.status_code}: {detail}")
        try:
            loaded = response.json()
        except ValueError as error:
            raise BackendError(response.status_code, "Pennylane answered something that is not JSON") from error
        if not isinstance(loaded, dict):
            raise BackendError(response.status_code, "Pennylane answered an unexpected document")
        return loaded

    async def all(
        self, path: str, filters: list[dict[str, Any]] | None = None, sort: str = "id"
    ) -> list[dict[str, Any]]:
        """Every item of a listing, the same `filter` and `sort` replayed on each page, de-duplicated by id."""
        params: dict[str, Any] = {"limit": PAGE_SIZE, "sort": sort}
        if filters:
            params["filter"] = json.dumps(filters, separators=(",", ":"))
        seen: dict[str, dict[str, Any]] = {}
        cursor: str | None = None
        while True:
            body = await self.get(path, {**params, **({"cursor": cursor} if cursor else {})})
            items = body.get("items")
            if not isinstance(items, list):
                raise BackendError(200, f"GET {path}: no `items` list")
            for item in items:
                if isinstance(item, dict) and "id" in item:
                    seen.setdefault(str(item["id"]), item)
            cursor = body.get("next_cursor") if body.get("has_more") else None
            if not cursor:
                return list(seen.values())
            if len(seen) >= MAX_ROWS:
                # Never answer half of a listing as if it were the whole of it.
                raise BackendError(200, f"GET {path}: more than {MAX_ROWS} rows; narrow the dates")
