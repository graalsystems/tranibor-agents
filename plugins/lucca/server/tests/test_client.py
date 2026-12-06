# SPDX-License-Identifier: Apache-2.0
"""The client: the token kept and renewed once, pages walked with the same filters, Lucca's errors typed."""

from __future__ import annotations

import httpx
import pytest

from tranibor_lucca import client as client_module
from tranibor_lucca.client import LuccaClient
from tranibor_lucca.config import Settings
from tranibor_lucca.errors import BackendError, NotFound
from tranibor_lucca.fake import FakeLucca


@pytest.fixture
def lucca() -> tuple[LuccaClient, FakeLucca]:
    fake = FakeLucca()
    return LuccaClient(Settings.from_env({"LUCCA_FAKE": "1"}), transport=httpx.MockTransport(fake)), fake


def _token_calls(fake: FakeLucca) -> int:
    return len([r for r in fake.calls if r.url.path == "/connect/token"])


async def test_the_token_is_kept_then_renewed_once_when_refused(lucca: tuple[LuccaClient, FakeLucca]) -> None:
    client, fake = lucca
    await client.get("/lucca-api/legal-entities")
    await client.get("/lucca-api/legal-entities")
    assert _token_calls(fake) == 1
    fake.tokens.clear()  # revoked at Lucca
    await client.get("/lucca-api/legal-entities")
    assert _token_calls(fake) == 2
    token_form = next(r for r in fake.calls if r.url.path == "/connect/token").content.decode()
    assert "scope=employees.readonly+employments.readonly+job-positions.readonly" in token_form


async def test_pages_are_walked_with_the_same_filters(lucca: tuple[LuccaClient, FakeLucca]) -> None:
    client, fake = lucca
    fake.page_cap = 2
    rows, related = await client.all("/lucca-api/employees", {"status": "active,upcoming"}, embedded=True)
    assert [r["id"] for r in rows] == ["101", "102", "103", "104", "105", "107"]
    assert set(related) == {"employment", "job-position", "department"} and len(related["job-position"]) == 6
    pages = [r for r in fake.calls if r.url.path == "/lucca-api/employees"]
    assert len(pages) == 3 and all(dict(r.url.params)["status"] == "active,upcoming" for r in pages)


async def test_the_legacy_leaves_are_walked_by_offset(
    lucca: tuple[LuccaClient, FakeLucca], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = lucca
    monkeypatch.setattr(client_module, "LEGACY_PAGE", 5)
    rows = await client.leaves({"date": "between,2026-12-01,2026-12-31", "leavePeriod.ownerId": "notequal,0"})
    assert len(rows) == 18
    assert [dict(r.url.params)["paging"] for r in fake.calls if r.url.path == "/api/v3/leaves"] == [
        "0,5",
        "5,5",
        "10,5",
        "15,5",
    ]


def _answering(status: int, body: object = None) -> LuccaClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/connect/token":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 1800})
        return httpx.Response(status, json=body)

    return LuccaClient(Settings.from_env({"LUCCA_FAKE": "1"}), transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("status", "body", "error", "words"),
    [
        (404, {"title": "Not Found"}, NotFound, "not found"),
        (403, {"title": "Missing scope employees.readonly"}, BackendError, "lack a scope"),
        (401, {"title": "Unauthorized"}, BackendError, "refused the credentials"),
        (500, {"title": "Internal Server Error"}, BackendError, "500"),
        (200, ["not", "an", "object"], BackendError, "unexpected"),
    ],
)
async def test_lucca_s_errors_are_typed(status: int, body: object, error: type[Exception], words: str) -> None:
    with pytest.raises(error, match=words):
        await _answering(status, body).get("/lucca-api/employees")


async def test_a_refused_client_application_says_so_without_its_secret() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_client"})

    client = LuccaClient(Settings.from_env({"LUCCA_FAKE": "1"}), transport=httpx.MockTransport(handler))
    with pytest.raises(BackendError, match="client application") as raised:
        await client.get("/lucca-api/employees")
    assert "fake-client-secret" not in str(raised.value)


async def test_an_unreachable_lucca_is_a_backend_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = LuccaClient(Settings.from_env({"LUCCA_FAKE": "1"}), transport=httpx.MockTransport(handler))
    with pytest.raises(BackendError, match="could not be reached"):
        await client.get("/lucca-api/employees")
