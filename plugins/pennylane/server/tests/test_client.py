# SPDX-License-Identifier: Apache-2.0
"""The client of Pennylane's Company API v2: its token, its cursor walk (the filter replayed on every page) and how
it names the vendor's errors."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tranibor_pennylane import client as client_module
from tranibor_pennylane.client import PennylaneClient, condition
from tranibor_pennylane.config import Settings
from tranibor_pennylane.errors import BackendError, NotFound


def _client(handler: Any) -> PennylaneClient:
    settings = Settings.from_env({"PENNYLANE_API_TOKEN": "token-for-tests"})
    return PennylaneClient(settings, transport=httpx.MockTransport(handler))


async def test_every_request_carries_the_token_and_is_a_get_to_the_vendor_api() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"company": {"id": 1}})

    await _client(handler).get("/me")
    assert str(seen[0].url) == "https://app.pennylane.com/api/external/v2/me"
    assert seen[0].headers["Authorization"] == "Bearer token-for-tests" and seen[0].method == "GET"


async def test_the_filter_and_sort_are_replayed_on_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "PAGE_SIZE", 2)
    seen: list[httpx.QueryParams] = []
    rows = [{"id": i} for i in range(5)]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params)
        offset = int(request.url.params.get("cursor", "0"))
        more = offset + 2 < len(rows)
        return httpx.Response(
            200,
            json={
                "items": rows[offset : offset + 2],
                "has_more": more,
                "next_cursor": str(offset + 2) if more else None,
            },
        )

    found = await _client(handler).all("/transactions", [condition("date", "gteq", "2026-11-01")])
    assert [r["id"] for r in found] == [0, 1, 2, 3, 4]
    assert len(seen) == 3
    assert all(json.loads(p["filter"]) == [{"field": "date", "operator": "gteq", "value": "2026-11-01"}] for p in seen)
    assert {p["sort"] for p in seen} == {"id"} and {p["limit"] for p in seen} == {"2"}


async def test_a_listing_past_the_ceiling_is_an_error_not_half_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ROWS", 3)
    count = iter(range(1000))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"items": [{"id": next(count)}, {"id": next(count)}], "has_more": True, "next_cursor": "x"}
        )

    with pytest.raises(BackendError, match="more than 3 rows"):
        await _client(handler).all("/customer_invoices")


@pytest.mark.parametrize(
    ("status", "body", "error", "text"),
    [
        (404, {"error": "Not found", "status": 404}, NotFound, "not found"),
        (401, {"error": "Unauthorized", "status": 401}, BackendError, "missing, invalid or expired"),
        (403, {"error": "Missing scope: transactions:readonly", "status": 403}, BackendError, "transactions:readonly"),
        (500, {"message": "boom"}, BackendError, "500: boom"),
    ],
)
async def test_the_vendor_s_errors_are_named(status: int, body: dict[str, Any], error: type, text: str) -> None:
    with pytest.raises(error, match=text):
        await _client(lambda _: httpx.Response(status, json=body)).get("/x")


async def test_an_unreachable_or_strange_vendor_is_a_backend_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(BackendError, match="could not be reached"):
        await _client(down).get("/x")
    with pytest.raises(BackendError, match="not JSON"):
        await _client(lambda _: httpx.Response(200, text="<html>")).get("/x")
    with pytest.raises(BackendError, match="no `items` list"):
        await _client(lambda _: httpx.Response(200, json={"data": []})).all("/x")
