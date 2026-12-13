# SPDX-License-Identifier: Apache-2.0
"""The Graph client: what Graph answers becomes a typed error; the person's token never leaves Graph."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tranibor_documents_sharepoint.errors import Failure
from tranibor_documents_sharepoint.graph import Graph

TOKEN = "the-persons-token"


def _graph(handler: Any) -> tuple[Graph, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        response = handler(request)
        assert isinstance(response, httpx.Response)
        return response

    return Graph(httpx.MockTransport(record)), seen


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (401, "InvalidAuthenticationToken", "identity_unavailable"),
        (403, "ErrorAccessDenied", "forbidden"),
        (404, "ErrorItemNotFound", "not_found"),
        (410, "ErrorGone", "not_found"),
        (400, "invalidRequest", "invalid_arguments"),
        (429, "TooManyRequests", "rate_limited"),
        (500, "generalException", "upstream_error"),
        (503, "serviceNotAvailable", "upstream_error"),
        (409, "conflict", "upstream_error"),
    ],
)
async def test_graph_errors_are_typed_and_quote_no_body(status: int, code: str, kind: str) -> None:
    body = {"error": {"code": code, "message": f"a message quoting data and {TOKEN}"}}
    graph, _ = _graph(lambda _: httpx.Response(status, json=body, headers={"Retry-After": "7"}))
    with pytest.raises(Failure) as raised:
        await graph.get(TOKEN, "/me")
    assert raised.value.code == kind
    assert code in str(raised.value)
    assert TOKEN not in str(raised.value) and "quoting" not in str(raised.value)
    if kind == "rate_limited":
        assert "retry after 7 s" in str(raised.value)


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"error": "text"}', b'{"error": {"code": "\xc3\xa9\xc3\xa9"}}'])
async def test_an_error_without_a_usable_code_is_unknown_never_its_text(body: bytes) -> None:
    graph, _ = _graph(lambda _: httpx.Response(500, content=body))
    with pytest.raises(Failure) as raised:
        await graph.get(TOKEN, "/me")
    assert "(unknown)" in str(raised.value)


async def test_an_unreachable_graph_is_an_upstream_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(Failure) as raised:
        await Graph(httpx.MockTransport(down)).get(TOKEN, "/me")
    assert raised.value.code == "upstream_error" and TOKEN not in str(raised.value)


@pytest.mark.parametrize("response", [httpx.Response(200, content=b"nope"), httpx.Response(200, json=["a list"])])
async def test_an_answer_that_is_not_a_json_object_is_an_upstream_error(response: httpx.Response) -> None:
    graph, _ = _graph(lambda _: response)
    with pytest.raises(Failure) as raised:
        await graph.get(TOKEN, "/me")
    assert raised.value.code == "upstream_error"


async def test_a_redirect_is_never_followed_and_the_token_goes_nowhere_else() -> None:
    """Graph answers a file's content with a redirect to another host: it is refused, not followed."""
    graph, seen = _graph(lambda _: httpx.Response(302, headers={"Location": "https://evil.example/steal"}))
    with pytest.raises(Failure) as raised:
        await graph.get(TOKEN, "/drives/d/items/i/content")
    assert raised.value.code == "upstream_error"
    assert [r.url.host for r in seen] == ["graph.microsoft.com"]


async def test_the_token_goes_in_the_authorization_header_only_and_to_graph_only() -> None:
    graph, seen = _graph(lambda _: httpx.Response(200, json={"value": []}))
    await graph.get(TOKEN, "/sites", {"search": "*"})
    await graph.post(TOKEN, "/search/query", {"requests": []})
    assert {r.url.host for r in seen} == {"graph.microsoft.com"}
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)
    assert all(TOKEN not in str(r.url) for r in seen)
    assert [r.method for r in seen] == ["GET", "POST"]


async def test_pages_follow_next_links_within_graph_up_to_the_cap() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(
            200,
            json={"value": [{"n": page}], "@odata.nextLink": f"https://graph.microsoft.com/v1.0/sites?page={page + 1}"},
        )

    graph, seen = _graph(handler)
    got = [page async for page in graph.pages(TOKEN, "/sites", {"page": "1"}, max_pages=3)]
    assert got == [[{"n": 1}], [{"n": 2}], [{"n": 3}]]
    assert len(seen) == 3, "the cap stops it though Graph has more"


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/v1.0/sites?page=2",
        "https://graph.microsoft.com.evil.example/v1.0/sites",
        "http://graph.microsoft.com/v1.0/sites",
        "https://graph.microsoft.com/beta/sites",
    ],
)
async def test_a_next_link_outside_graph_is_refused_and_never_called(link: str) -> None:
    graph, seen = _graph(lambda _: httpx.Response(200, json={"value": [], "@odata.nextLink": link}))
    with pytest.raises(Failure) as raised:
        _ = [page async for page in graph.pages(TOKEN, "/sites", {}, max_pages=3)]
    assert raised.value.code == "upstream_error"
    assert len(seen) == 1
