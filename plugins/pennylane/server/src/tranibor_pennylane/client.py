# SPDX-License-Identifier: Apache-2.0
"""Pennylane's API v2, read only: the one place that talks to it.

- **Only GET.** The client has no other method, and `tests/test_client.py` proves no request of any tool is anything
  else. The company token is the only credential, sent as `Authorization: Bearer`; it is never logged nor echoed.
- **Pagination** is Pennylane's opaque cursor (`items`, `has_more`, `next_cursor`). The cursor does not encode the
  filters, so `scan` replays them on every page: forgetting them would return unfiltered rows from page 2.
- **Typed errors**: 401 and 403 are `backend_error` that say which (an invalid token; the scope that is missing),
  404 `not_found`, 429 waits what Pennylane asks if that is short and else `rate_limited`, a 5xx or a network error is
  retried twice then `backend_error`. A 429 body is plain text, not JSON.
- **No bank detail leaves this file**: a key named like one (`iban`, `billing_iban`, ...) is dropped from every
  answer as it is read, so no cache and no mapper ever holds it.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import structlog

from . import __version__
from .config import API_URL
from .errors import Failure
from .guard import is_bank_name, redact

log = structlog.get_logger("tranibor_pennylane")

PAGE = 100
MAX_ERROR_TEXT = 200
RETRIES = 2
RETRY_AFTER = re.compile(r"in (\d+) seconds?", re.IGNORECASE)

Sleep = Callable[[float], Awaitable[None]]


def strip_bank_keys(value: Any) -> Any:
    """`value` without any key named like a bank detail, at every depth."""
    if isinstance(value, dict):
        return {k: strip_bank_keys(v) for k, v in value.items() if not (isinstance(k, str) and is_bank_name(k))}
    if isinstance(value, list):
        return [strip_bank_keys(v) for v in value]
    return value


def _one_line(text: str) -> str:
    return redact(" ".join(text.split()))[:MAX_ERROR_TEXT]


def _upstream_message(response: httpx.Response) -> str:
    """The short message Pennylane gave (`{"error": "...", "status": 403}`), or empty."""
    try:
        body = response.json()
    except ValueError:
        return _one_line(response.text)
    if isinstance(body, dict):
        for key in ("error", "message"):
            if isinstance(body.get(key), str):
                return _one_line(body[key])
    return ""


class Pennylane:
    def __init__(
        self,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        base_url: str = API_URL,
        sleep: Sleep = asyncio.sleep,
        max_wait: float = 10.0,
        max_scan_pages: int = 60,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            transport=transport,
            timeout=httpx.Timeout(30.0),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": f"tranibor-pennylane/{__version__}",
            },
        )
        self._sleep = sleep
        self._max_wait = max_wait
        self.max_scan_pages = max_scan_pages

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """One GET, with the waits and retries described above; the parsed object, bank keys dropped."""
        rate_waits = 0
        failures = 0
        while True:
            try:
                response = await self._http.get(path.lstrip("/"), params=params)
            except httpx.HTTPError as exc:
                failures += 1
                if failures > RETRIES:
                    raise Failure("backend_error", f"Pennylane could not be reached ({type(exc).__name__})") from None
                await self._sleep(0.5 * failures)
                continue
            status = response.status_code
            if status == 429:
                wait = self._retry_after(response)
                if rate_waits >= 2 or wait > self._max_wait:
                    raise Failure(
                        "rate_limited", f"Pennylane's quota is spent: retry in {wait:g} seconds", status
                    ) from None
                rate_waits += 1
                log.info("rate_limited", wait=wait)
                await self._sleep(wait)
                continue
            if status >= 500:
                failures += 1
                if failures > RETRIES:
                    raise Failure("backend_error", f"Pennylane answered {status}", status)
                await self._sleep(0.5 * failures)
                continue
            if status == 200:
                await self._respect_quota(response)
                try:
                    body = response.json()
                except ValueError:
                    raise Failure("backend_error", "Pennylane answered something that is not JSON", status) from None
                if not isinstance(body, dict):
                    raise Failure("backend_error", "Pennylane answered something that is not an object", status)
                return dict(strip_bank_keys(body))
            raise self._refusal(status, response)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        header = response.headers.get("retry-after")
        if header and header.strip().isdigit():
            return float(header.strip())
        found = RETRY_AFTER.search(response.text)
        return float(found.group(1)) if found else 5.0

    async def _respect_quota(self, response: httpx.Response) -> None:
        """Pennylane lets 25 calls through in 5 seconds: when it says none is left, wait its reset (if short)."""
        remaining, reset = response.headers.get("ratelimit-remaining"), response.headers.get("ratelimit-reset")
        if remaining == "0" and reset and reset.isdigit() and 0 < int(reset) <= self._max_wait:
            await self._sleep(float(reset))

    @staticmethod
    def _refusal(status: int, response: httpx.Response) -> Failure:
        said = _upstream_message(response)
        if status == 401:
            return Failure(
                "backend_error",
                "Pennylane refused the token (401): it is missing, invalid, revoked or expired; generate a new one",
                status,
            )
        if status == 403:
            return Failure("backend_error", f"Pennylane refused (403), the token lacks a scope: {said}", status)
        if status == 404:
            return Failure("not_found", "Pennylane has no such object", status)
        return Failure("backend_error", f"Pennylane answered {status}" + (f": {said}" if said else ""), status)

    async def scan(
        self, path: str, filters: list[dict[str, str]] | None = None, *, sort: str = "id"
    ) -> list[dict[str, Any]]:
        """Every row of a list endpoint, in `sort` order, the filters replayed on every page.

        More than `max_scan_pages` pages is `not_supported`: an honest total needs the whole list, and a list that
        large is the caller's to narrow."""
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(self.max_scan_pages):
            params = {"limit": str(PAGE), "sort": sort}
            if filters:
                params["filter"] = json.dumps(filters, separators=(",", ":"))
            if cursor:
                params["cursor"] = cursor
            page = await self.get(path, params)
            items = page.get("items")
            if not isinstance(items, list):
                raise Failure("backend_error", f"Pennylane's {path} answered without `items`")
            rows.extend(item for item in items if isinstance(item, dict))
            if not page.get("has_more"):
                return rows
            cursor = page.get("next_cursor")
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise Failure("backend_error", f"Pennylane's {path} gave no usable next cursor")
            seen.add(cursor)
        raise Failure(
            "not_supported",
            f"more than {self.max_scan_pages * PAGE} rows of {path.strip('/')} match on Pennylane's side: "
            "narrow the question (issued_from and issued_to, a customer or a supplier)",
        )
