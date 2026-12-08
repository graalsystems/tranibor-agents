# SPDX-License-Identifier: Apache-2.0
"""Lucca's public API, read only: the one place that talks to it.

- **Only GET.** The client has no other method, and `tests/test_client.py` proves no request of any tool is anything
  else. The API key is the only credential, sent as `Authorization: lucca application=<key>`; it is never logged nor
  echoed.
- **Two dialects.** The v3 directory and absences APIs (`/api/v3/...`) page with `paging=<offset>,<limit>` and answer
  `{"data": {"items": [...]}}`; the remuneration API (`/remuneration/api/...`) pages with a continuation token
  (`next`) and answers `{"items": [...], "next": ...}`. `scan_v3` and `scan_remuneration` read every page of each,
  the filters replayed on every request.
- **Typed errors**: 401 and 403 are `backend_error` that say which, 404 `not_found`, 429 waits what Lucca asks if
  that is short and else `rate_limited`, a 5xx or a network error is retried twice then `backend_error`.
- **No bank, pay or medical field leaves this file**: a key named like a bank detail, or one of the personal fields
  of Lucca's user (`rib`, `insuranceNumber`, `birthDate`, `personalEmail`, `theoreticalRemuneration`, ...), is dropped
  from every answer as it is read, so no cache and no mapper ever holds it.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import structlog

from . import __version__
from .errors import Failure
from .guard import is_bank_name, redact

log = structlog.get_logger("tranibor_lucca")

V3_PAGE = 1000
REMUNERATION_PAGE = 50
MAX_ERROR_TEXT = 200
RETRIES = 2
RETRY_AFTER = re.compile(r"in (\d+) seconds?", re.IGNORECASE)

#: Fields of a Lucca user or contract that the profile has no place for: dropped as they are read (compared
#: lower-cased).
PERSONAL_KEYS = frozenset(
    {
        "insurancenumber", "birthdate", "personalemail", "personalmobile", "professionalmobile", "directline",
        "address", "gender", "nationalityid", "unitsellprice", "applicationdata", "theoreticalremuneration",
        "extendeddata", "personalcard", "corporatecard", "quote",
    }
)  # fmt: skip

Sleep = Callable[[float], Awaitable[None]]


def strip_private_keys(value: Any) -> Any:
    """`value` without any key named like a bank detail or one of Lucca's personal fields, at every depth."""
    if isinstance(value, dict):
        return {
            k: strip_private_keys(v)
            for k, v in value.items()
            if not (isinstance(k, str) and (is_bank_name(k) or k.lower() in PERSONAL_KEYS))
        }
    if isinstance(value, list):
        return [strip_private_keys(v) for v in value]
    return value


def _one_line(text: str) -> str:
    return redact(" ".join(text.split()))[:MAX_ERROR_TEXT]


def _upstream_message(response: httpx.Response) -> str:
    """The short message Lucca gave, or empty (its error body is not specified: any text is cut to one line)."""
    try:
        body = response.json()
    except ValueError:
        return _one_line(response.text)
    if isinstance(body, dict):
        for key in ("message", "detail", "title", "error"):
            if isinstance(body.get(key), str):
                return _one_line(body[key])
    return ""


class Lucca:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        sleep: Sleep = asyncio.sleep,
        max_wait: float = 10.0,
        max_scan_pages: int = 60,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            transport=transport,
            timeout=httpx.Timeout(30.0),
            headers={
                "Authorization": f"lucca application={api_key}",
                "Accept": "application/json",
                "User-Agent": f"tranibor-lucca/{__version__}",
            },
        )
        self._sleep = sleep
        self._max_wait = max_wait
        self.max_scan_pages = max_scan_pages

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        """One GET, with the waits and retries described above; the parsed JSON, private keys dropped."""
        rate_waits = 0
        failures = 0
        while True:
            try:
                response = await self._http.get(path.lstrip("/"), params=params)
            except httpx.HTTPError as exc:
                failures += 1
                if failures > RETRIES:
                    raise Failure("backend_error", f"Lucca could not be reached ({type(exc).__name__})") from None
                await self._sleep(0.5 * failures)
                continue
            status = response.status_code
            if status == 429:
                wait = self._retry_after(response)
                if rate_waits >= 2 or wait > self._max_wait:
                    raise Failure(
                        "rate_limited", f"Lucca's quota is spent: retry in {wait:g} seconds", status
                    ) from None
                rate_waits += 1
                log.info("rate_limited", wait=wait)
                await self._sleep(wait)
                continue
            if status >= 500:
                failures += 1
                if failures > RETRIES:
                    raise Failure("backend_error", f"Lucca answered {status}", status)
                await self._sleep(0.5 * failures)
                continue
            if status == 200:
                try:
                    body = response.json()
                except ValueError:
                    raise Failure("backend_error", "Lucca answered something that is not JSON", status) from None
                return strip_private_keys(body)
            raise self._refusal(status, response)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        header = response.headers.get("retry-after")
        if header and header.strip().isdigit():
            return float(header.strip())
        found = RETRY_AFTER.search(response.text)
        return float(found.group(1)) if found else 5.0

    @staticmethod
    def _refusal(status: int, response: httpx.Response) -> Failure:
        said = _upstream_message(response)
        if status == 401:
            return Failure(
                "backend_error",
                "Lucca refused the API key (401): it is missing, invalid or revoked; generate a new one",
                status,
            )
        if status == 403:
            return Failure(
                "backend_error",
                "Lucca refused (403): the key's rights do not cover this read" + (f" ({said})" if said else ""),
                status,
            )
        if status == 404:
            return Failure("not_found", "Lucca has no such object", status)
        return Failure("backend_error", f"Lucca answered {status}" + (f": {said}" if said else ""), status)

    async def scan_v3(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        """Every row of a v3 list (`{"data": {"items": [...]}}`), `paging` walked, `params` replayed on every page.

        More than `max_scan_pages` pages is `not_supported`: an honest total needs the whole list, and a list that
        large is the caller's to narrow."""
        rows: list[dict[str, Any]] = []
        for page in range(self.max_scan_pages):
            body = await self.get(path, {**params, "paging": f"{page * V3_PAGE},{V3_PAGE}"})
            data = body.get("data") if isinstance(body, dict) else None
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise Failure("backend_error", f"Lucca's {path} answered without `data.items`")
            rows.extend(item for item in items if isinstance(item, dict))
            if len(items) < V3_PAGE:
                return rows
        raise Failure(
            "not_supported",
            f"more than {self.max_scan_pages * V3_PAGE} rows of {path.strip('/')} match on Lucca's side: "
            "narrow the question (a shorter date range, a person)",
        )

    async def scan_remuneration(
        self,
        path: str,
        params: dict[str, str],
        *,
        stop: Callable[[list[dict[str, Any]]], bool] = lambda page: False,
    ) -> list[dict[str, Any]]:
        """Rows of a remuneration list (`{"items": [...], "next": <token or null>}`), the token followed, `params`
        replayed. `stop` sees each page and may end the read early (the list is sorted, newest period first)."""
        rows: list[dict[str, Any]] = []
        token: str | None = None
        seen: set[str] = set()
        for _ in range(self.max_scan_pages):
            query = {**params, "limit": str(REMUNERATION_PAGE), "fields.root": "next"}
            if token:
                query["page"] = token
            body = await self.get(path, query)
            items = body.get("items") if isinstance(body, dict) else None
            if not isinstance(items, list):
                raise Failure("backend_error", f"Lucca's {path} answered without `items`")
            page = [item for item in items if isinstance(item, dict)]
            rows.extend(page)
            token = body.get("next")
            if not token or stop(page):
                return rows
            if not isinstance(token, str) or token in seen:
                raise Failure("backend_error", f"Lucca's {path} gave no usable next token")
            seen.add(token)
        raise Failure(
            "not_supported",
            f"more than {self.max_scan_pages * REMUNERATION_PAGE} rows of {path.strip('/')} to read: "
            "narrow the question (a person)",
        )
