# SPDX-License-Identifier: Apache-2.0
"""The client of Pennylane's API v2: only GET, the cursor and its filter, the typed errors, the waits."""

from __future__ import annotations

import json

import httpx
import pytest

from tranibor_pennylane.client import Pennylane
from tranibor_pennylane.errors import Failure
from tranibor_pennylane.fake import TOKEN, FakePennylane

from .conftest import Mcp
from .test_descriptor import CALLS


class Clock:
    """A sleep that records instead of waiting."""

    def __init__(self) -> None:
        self.slept: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)


def client(fake: FakePennylane, sleep: Clock | None = None, **kwargs: object) -> Pennylane:
    return Pennylane(TOKEN, httpx.MockTransport(fake), sleep=sleep or Clock(), **kwargs)  # type: ignore[arg-type]


def test_every_request_of_every_tool_is_a_get_with_the_company_token(mcp: Mcp) -> None:
    for tool, arguments in CALLS:
        mcp.call(tool, **arguments)
    assert mcp.fake.requests
    assert {r.method for r in mcp.fake.requests} == {"GET"}
    assert {r.headers["authorization"] for r in mcp.fake.requests} == {f"Bearer {TOKEN}"}
    assert {r.url.host for r in mcp.fake.requests} == {"app.pennylane.com"}


def test_the_client_has_no_way_to_write() -> None:
    assert not [m for m in dir(Pennylane) if m.lstrip("_") in ("post", "put", "patch", "delete", "request", "send")]


async def test_a_scan_reads_every_page_and_replays_the_filter_on_each() -> None:
    fake = FakePennylane(page_cap=2)
    rows = await client(fake).scan("/customer_invoices", [{"field": "date", "operator": "gteq", "value": "2026-06-01"}])
    assert [r["id"] for r in rows] == [3, 4, 5, 6, 7, 8]
    pages = [r for r in fake.requests if r.url.path.endswith("/customer_invoices")]
    assert len(pages) == 3
    assert all("filter" in r.url.params for r in pages), "page 2+ would return rows the filter excludes"
    assert [r.url.params.get("cursor") is not None for r in pages] == [False, True, True]


def test_a_scan_that_forgot_the_filter_on_page_two_would_be_wrong() -> None:
    """The fake behaves as Pennylane does: the cursor does not encode the filter. This is the failure the replay prevents."""
    fake = FakePennylane(page_cap=2)
    http = httpx.Client(transport=httpx.MockTransport(fake), headers={"Authorization": f"Bearer {TOKEN}"})
    base = "https://app.pennylane.com/api/external/v2/customer_invoices"
    flt = '[{"field":"date","operator":"gteq","value":"2026-06-30"}]'
    first = http.get(base, params={"limit": 2, "sort": "id", "filter": flt}).json()
    forgot = http.get(base, params={"limit": 2, "sort": "id", "cursor": first["next_cursor"]}).json()
    kept = http.get(base, params={"limit": 2, "sort": "id", "filter": flt, "cursor": first["next_cursor"]}).json()
    assert [r["id"] for r in first["items"]] == [4, 5]
    assert [r["id"] for r in kept["items"]] == [6, 8]
    assert [r["id"] for r in forgot["items"]] == [6, 7], (
        "invoice 7 is dated 2026-06-15: unfiltered rows from the cursor on"
    )


async def test_more_pages_than_the_cap_is_not_supported_rather_than_a_wrong_total() -> None:
    with pytest.raises(Failure) as failure:
        await client(FakePennylane(page_cap=1), max_scan_pages=3).scan("/customer_invoices")
    assert failure.value.code == "not_supported" and "narrow" in str(failure.value)


async def test_a_cursor_that_does_not_move_is_a_backend_error_not_a_loop() -> None:
    def stuck(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": 1}], "has_more": True, "next_cursor": "same"})

    with pytest.raises(Failure) as failure:
        await Pennylane(TOKEN, httpx.MockTransport(stuck), max_scan_pages=10).scan("/x")
    assert failure.value.code == "backend_error"


async def test_401_names_the_token_and_403_names_the_scope() -> None:
    fake = FakePennylane()
    with pytest.raises(Failure) as bad:
        await Pennylane("wrong", httpx.MockTransport(fake)).get("/me")
    assert str(bad.value).startswith("backend_error: Pennylane refused the token (401)") and "wrong" not in str(
        bad.value
    )
    fake.scopes = frozenset()
    with pytest.raises(Failure) as scope:
        await client(fake).get("/customers")
    assert scope.value.code == "backend_error" and "customers:readonly" in str(scope.value)


async def test_404_is_not_found() -> None:
    with pytest.raises(Failure) as failure:
        await client(FakePennylane()).get("/customer_invoices/999")
    assert failure.value.code == "not_found"


async def test_a_429_in_plain_text_is_waited_for_then_retried() -> None:
    fake = FakePennylane()
    fake.rate_limit_after = 0
    sleep = Clock()

    def lift(request: httpx.Request) -> httpx.Response:
        if len(sleep.slept) >= 1:
            fake.rate_limit_after = None
        return fake(request)

    answer = await Pennylane(TOKEN, httpx.MockTransport(lift), sleep=sleep).get("/me")
    assert answer["company"]["name"] == "Boreal Conseil" and sleep.slept == [2.0]


async def test_a_429_that_asks_for_too_long_is_rate_limited_and_says_for_how_long() -> None:
    fake = FakePennylane()
    fake.rate_limit_after, fake.retry_in = 0, 60
    sleep = Clock()
    with pytest.raises(Failure) as failure:
        await client(fake, sleep).get("/me")
    assert str(failure.value) == "rate_limited: Pennylane's quota is spent: retry in 60 seconds" and sleep.slept == []


async def test_a_429_that_never_lifts_gives_up_after_two_waits() -> None:
    fake = FakePennylane()
    fake.rate_limit_after = 0
    sleep = Clock()
    with pytest.raises(Failure) as failure:
        await client(fake, sleep).get("/me")
    assert failure.value.code == "rate_limited" and sleep.slept == [2.0, 2.0]


async def test_a_5xx_is_retried_twice_then_a_backend_error() -> None:
    fake = FakePennylane()
    fake.fail_next = [502, 503]
    assert (await client(fake).get("/me"))["company"]
    fake.fail_next = [500, 500, 500]
    with pytest.raises(Failure) as failure:
        await client(fake).get("/me")
    assert failure.value.code == "backend_error" and "500" in str(failure.value)


async def test_a_network_failure_is_a_backend_error_that_leaks_nothing() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom with Bearer secret-token")

    with pytest.raises(Failure) as failure:
        await Pennylane("secret-token", httpx.MockTransport(down), sleep=Clock()).get("/me")
    assert "secret-token" not in str(failure.value) and failure.value.code == "backend_error"


async def test_an_exhausted_quota_header_makes_the_next_call_wait_its_reset() -> None:
    def spent(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": []}, headers={"ratelimit-remaining": "0", "ratelimit-reset": "3"})

    sleep = Clock()
    await Pennylane(TOKEN, httpx.MockTransport(spent), sleep=sleep).get("/x")
    assert sleep.slept == [3.0]


async def test_an_answer_that_is_not_an_object_is_a_backend_error() -> None:
    with pytest.raises(Failure) as failure:
        await Pennylane(TOKEN, httpx.MockTransport(lambda r: httpx.Response(200, json=[1]))).get("/x")
    assert failure.value.code == "backend_error"


def test_the_error_body_of_pennylane_is_one_short_redacted_line() -> None:
    body = {"error": "x " * 400 + "FR7630006000011234567890189", "status": 400}
    response = httpx.Response(400, json=body)
    text = str(Pennylane._refusal(400, response))
    assert len(text) < 300 and "FR76" not in text and json.dumps(body)[:10] not in text
