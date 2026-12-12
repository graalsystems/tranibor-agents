# SPDX-License-Identifier: Apache-2.0
"""The profile's promise, proven to be proven: the conformance suite fails on a tenant that does not trim what a
person sees. Without these, a green `test_conformance.py` could mean a fake that never differed between people."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient
from tranibor_documents_conformance import Conformance

from tranibor_documents_sharepoint.app import build_app
from tranibor_documents_sharepoint.config import Settings
from tranibor_documents_sharepoint.fake import ALEX, CAMILLE, MEMBERS, FakeFile, FakeGraph

from .conftest import BASE, TOKEN, Mcp, make_target


class LeakyAtSearch(FakeGraph):
    """A tenant that forgets, in a search, who is asking."""

    def search(self, who: str, body: Any) -> httpx.Response:
        return super().search(CAMILLE, body)


class LeakyAtRead(FakeGraph):
    """A tenant that checks rights in a search but not when an item is opened."""

    def item(self, who: str, drive: str, item: str, workbook: str | None) -> httpx.Response:
        return super().item(CAMILLE, drive, item, workbook)


class IgnoresItemRights(FakeGraph):
    """A tenant where a file is as visible as its site: a right given to one person on one file is ignored."""

    def sees(self, who: str, doc: FakeFile) -> bool:
        return who in MEMBERS[doc.site]


def served_by(fake: FakeGraph) -> Iterator[Mcp]:
    app = build_app(Settings.from_env({"DOCUMENTS_SHAREPOINT_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}))
    app.state.runtime.tools.graph.transport = httpx.MockTransport(fake)
    app.state.runtime.fake = fake
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield Mcp(client)


async def run(name: str, mcp: Mcp) -> None:
    outcome = getattr(Conformance(), name)(make_target(mcp))
    if inspect.isawaitable(outcome):
        await outcome


PROMISE = "test_a_persons_private_document_is_neither_found_nor_read_by_another"


async def test_the_promise_holds_on_the_real_fake(mcp: Mcp) -> None:
    await run(PROMISE, mcp)


@pytest.mark.parametrize("leaky", [LeakyAtSearch, LeakyAtRead, IgnoresItemRights])
async def test_the_suite_catches_a_tenant_that_does_not_trim(leaky: type[FakeGraph]) -> None:
    for mcp in served_by(leaky()):
        with pytest.raises(AssertionError):
            await run(PROMISE, mcp)


async def test_the_fake_really_differs_between_people(mcp: Mcp) -> None:
    """The conformance is only as good as the tenant: each person's private document is invisible to the other."""
    assert mcp.call("search_documents", query="tangerine")["items"]
    assert not mcp.call("search_documents", person=f"fake:{ALEX}", query="tangerine")["items"]
    assert mcp.call("search_documents", person=f"fake:{ALEX}", query="graphite")["items"]
    assert not mcp.call("search_documents", query="graphite")["items"]
