# SPDX-License-Identifier: Apache-2.0
"""The client of BoondManager's external API: the JWT it signs, its paging, and how it names the vendor's errors."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from tranibor_boondmanager import client as client_module
from tranibor_boondmanager.client import BoondClient, client_jwt
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.errors import BackendError, Conflict, NotFound

ACCOUNT = {
    "BOONDMANAGER_USER_TOKEN": "user-token",
    "BOONDMANAGER_CLIENT_TOKEN": "client-token",
    "BOONDMANAGER_CLIENT_KEY": "client-key",
}


def _client(handler: Any) -> BoondClient:
    return BoondClient(Settings.from_env(ACCOUNT), transport=httpx.MockTransport(handler))


def _unpad(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def test_the_jwt_is_hs256_over_the_two_tokens_signed_with_the_client_key() -> None:
    header, payload, signature = client_jwt("u", "c", "k").split(".")
    assert json.loads(_unpad(header)) == {"alg": "HS256", "typ": "JWT"}
    assert json.loads(_unpad(payload)) == {"userToken": "u", "clientToken": "c"}
    expected = hmac.new(b"k", f"{header}.{payload}".encode(), hashlib.sha256).digest()
    assert _unpad(signature) == expected


async def test_every_request_carries_the_jwt_and_goes_to_the_vendor_api() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"id": "1"}})

    assert await _client(handler).item("/resources/1") == {"id": "1"}
    assert str(seen[0].url) == "https://ui.boondmanager.com/api/resources/1"
    assert seen[0].headers["X-Jwt-Client-Boondmanager"] == client_jwt("user-token", "client-token", "client-key")


async def test_a_listing_is_walked_page_by_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "PAGE_SIZE", 2)
    rows = [{"id": str(i)} for i in range(5)]

    def handler(request: httpx.Request) -> httpx.Response:
        page, size = int(request.url.params["page"]), int(request.url.params["maxResults"])
        chunk = rows[(page - 1) * size : page * size]
        return httpx.Response(200, json={"data": chunk, "meta": {"totals": {"rows": len(rows)}}})

    assert [r["id"] for r in await _client(handler).all("/resources")] == ["0", "1", "2", "3", "4"]


async def test_a_walk_that_ends_short_of_the_announced_total_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "PAGE_SIZE", 2)

    def handler(request: httpx.Request) -> httpx.Response:
        data = [{"id": "a"}, {"id": "b"}] if request.url.params["page"] == "1" else []
        return httpx.Response(200, json={"data": data, "meta": {"totals": {"rows": 9}}})

    with pytest.raises(BackendError, match="2 rows received of 9"):
        await _client(handler).all("/resources")


@pytest.mark.parametrize(
    ("status", "body", "error", "text"),
    [
        (404, {}, NotFound, "not found"),
        (422, {"errors": [{"code": "4324", "detail": "capped order"}]}, Conflict, "capped order"),
        (401, {}, BackendError, "credentials"),
        (403, {}, BackendError, "credentials"),
        (500, {"errors": [{"code": "x", "detail": "boom"}]}, BackendError, "500: boom"),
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
    with pytest.raises(BackendError, match="no `data` object"):
        await _client(lambda _: httpx.Response(200, json={"data": []})).item("/x")
