# SPDX-License-Identifier: Apache-2.0
"""The one place that talks to Lucca: typed errors, waits and retries, only GET, no private key kept."""

from __future__ import annotations

import httpx
import pytest

from tranibor_lucca import client as client_module
from tranibor_lucca.client import Lucca, strip_private_keys
from tranibor_lucca.errors import Failure

BASE = "https://boreal.ilucca.net"


def lucca(handler: httpx.MockTransport, **kwargs: object) -> tuple[Lucca, list[float]]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    return Lucca("k" * 12, BASE, handler, sleep=sleep, **kwargs), slept  # type: ignore[arg-type]


async def failure(client: Lucca) -> Failure:
    with pytest.raises(Failure) as caught:
        await client.get("/api/v3/users")
    return caught.value


async def test_the_key_goes_in_lucca_s_own_header_and_nothing_else_is_sent() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"items": []}})

    client, _ = lucca(httpx.MockTransport(handler))
    await client.get("/api/v3/users", {"paging": "0,1"})
    assert seen[0].headers["authorization"] == f"lucca application={'k' * 12}"
    assert seen[0].method == "GET" and str(seen[0].url).startswith(BASE)


@pytest.mark.parametrize(
    ("status", "code", "text"),
    [
        (401, "backend_error", "refused the API key (401)"),
        (403, "backend_error", "rights do not cover this read"),
        (404, "not_found", "no such object"),
        (400, "backend_error", "answered 400: bad date"),
    ],
)
async def test_statuses_become_typed_errors(status: int, code: str, text: str) -> None:
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(status, json={"message": "bad date"})))
    found = await failure(client)
    assert (found.code, text in str(found)) == (code, True)
    assert "k" * 12 not in str(found)


async def test_a_5xx_is_retried_twice_then_a_backend_error() -> None:
    calls = []
    client, slept = lucca(httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(503, text="down")))
    found = await failure(client)
    assert found.code == "backend_error" and len(calls) == 3 and len(slept) == 2


async def test_a_network_error_is_retried_then_said() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client, _ = lucca(httpx.MockTransport(boom))
    assert "could not be reached (ConnectError)" in str(await failure(client))


async def test_a_short_429_is_waited_out_and_a_long_one_is_rate_limited() -> None:
    answers = iter([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"data": {}})])
    client, slept = lucca(httpx.MockTransport(lambda r: next(answers)))
    await client.get("/api/v3/users")
    assert slept == [2.0]
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(429, text="retry in 60 seconds")))
    found = await failure(client)
    assert found.code == "rate_limited" and "retry in 60 seconds" in str(found)


async def test_an_answer_that_is_not_json_or_has_no_items_is_a_backend_error() -> None:
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    assert (await failure(client)).code == "backend_error"
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {}})))
    with pytest.raises(Failure, match=r"without `data\.items`"):
        await client.scan_v3("/api/v3/users", {})


async def test_private_keys_are_dropped_as_the_answer_is_read() -> None:
    body = {"data": {"items": [{"id": 1, "iban": "x", "bankName": "b", "rib": "r", "birthDate": "d", "name": "n"}]}}
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert await client.get("/api/v3/users") == {"data": {"items": [{"id": 1, "name": "n"}]}}
    assert strip_private_keys({"a": [{"applicationData": {"theoreticalRemuneration": 1}, "ok": 2}]}) == {
        "a": [{"ok": 2}]
    }


async def test_scan_v3_walks_every_page_and_replays_the_params(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "V3_PAGE", 2)
    asked: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        asked.append(params)
        offset, limit = (int(n) for n in params["paging"].split(","))
        items = [{"id": n} for n in range(5)][offset : offset + limit]
        return httpx.Response(200, json={"data": {"items": items}})

    client, _ = lucca(httpx.MockTransport(handler))
    rows = await client.scan_v3("/api/v3/users", {"formerEmployees": "true"})
    assert [r["id"] for r in rows] == [0, 1, 2, 3, 4]
    assert [p["paging"] for p in asked] == ["0,2", "2,2", "4,2"]
    assert all(p["formerEmployees"] == "true" for p in asked)


async def test_scan_v3_refuses_an_answer_larger_than_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "V3_PAGE", 1)
    client, _ = lucca(
        httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {"items": [{"id": 1}]}})), max_scan_pages=3
    )
    with pytest.raises(Failure) as caught:
        await client.scan_v3("/api/v3/users", {})
    assert caught.value.code == "not_supported" and "more than 3 rows" in str(caught.value)


async def test_scan_remuneration_follows_the_token_and_stops_on_a_repeat() -> None:
    pages = {None: {"items": [{"id": 1}], "next": "a"}, "a": {"items": [{"id": 2}], "next": "a"}}
    client, _ = lucca(httpx.MockTransport(lambda r: httpx.Response(200, json=pages[r.url.params.get("page")])))
    with pytest.raises(Failure, match="no usable next token"):
        await client.scan_remuneration("/remuneration/api/variable-items", {})
