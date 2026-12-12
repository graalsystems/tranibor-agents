# SPDX-License-Identifier: Apache-2.0
"""The profile's promise, proven to be proven: the conformance suite fails on a site that does not trim what a
person sees, and two members with their own credentials get different results."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient
from tranibor_documents_conformance import Conformance

from tranibor_documents_confluence.app import build_app
from tranibor_documents_confluence.config import Settings
from tranibor_documents_confluence.fake import CAMILLE, MEMBERS, FakeConfluence, FakePage

from .conftest import ALEX_PERSON, BASE, TOKEN, Mcp, make_target


class LeakyAtSearch(FakeConfluence):
    """A site that forgets, in a search, who is asking."""

    def search(self, who: str, params: dict[str, str]) -> httpx.Response:
        return super().search(CAMILLE, params)


class LeakyAtRead(FakeConfluence):
    """A site that checks rights in a search but not when a page is opened."""

    def content(self, who: str, kind: str, identifier: str, params: dict[str, str]) -> httpx.Response:
        return super().content(CAMILLE, kind, identifier, params)


class IgnoresPageRestrictions(FakeConfluence):
    """A site where a page is as visible as its space: a restriction on one page is ignored."""

    def sees(self, who: str, page: FakePage) -> bool:
        return who in MEMBERS[page.space]


def served_by(fake: FakeConfluence) -> Iterator[Mcp]:
    app = build_app(Settings.from_env({"DOCUMENTS_CONFLUENCE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}))
    app.state.runtime.tools.confluence.transport = httpx.MockTransport(fake)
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


@pytest.mark.parametrize("leaky", [LeakyAtSearch, LeakyAtRead, IgnoresPageRestrictions])
async def test_the_suite_catches_a_site_that_does_not_trim(leaky: type[FakeConfluence]) -> None:
    for mcp in served_by(leaky()):
        with pytest.raises(AssertionError):
            await run(PROMISE, mcp)


def titles(answer: dict[str, Any]) -> set[str]:
    return {item["title"] for item in answer["items"]}


def test_two_members_with_different_credentials_get_different_results(mcp: Mcp) -> None:
    camille = mcp.call("search_documents", query="lighthouse")
    alex = mcp.call("search_documents", person=ALEX_PERSON, query="lighthouse")
    sam = mcp.call("search_documents", person="sam.petit@example.test:sam-token", query="lighthouse")
    assert titles(camille) == titles(alex) == {"Lighthouse roadmap", "Lighthouse budget"}
    assert titles(sam) == {"Lighthouse roadmap"}, "Sam is in Engineering only"
    assert mcp.call("search_documents", query="tangerine")["items"]
    assert not mcp.call("search_documents", person=ALEX_PERSON, query="tangerine")["items"]
    assert mcp.call("search_documents", person=ALEX_PERSON, query="graphite")["items"]
    assert not mcp.call("search_documents", query="graphite")["items"]


def test_the_spaces_listed_are_the_persons_own(mcp: Mcp) -> None:
    camille = [c["id"] for c in mcp.call("list_containers")["items"]]
    alex = [c["id"] for c in mcp.call("list_containers", person=ALEX_PERSON)["items"]]
    sam = [c["id"] for c in mcp.call("list_containers", person="sam.petit@example.test:sam-token")["items"]]
    assert sorted(camille) == sorted(["ENG", "HR", "~5b10ac8d82e05b22cc7d4ef5"])
    assert sorted(alex) == ["ENG", "HR"]
    assert sam == ["ENG"]


def test_a_page_restricted_to_one_member_is_not_found_by_another(mcp: Mcp) -> None:
    found = mcp.call("search_documents", query="graphite", person=ALEX_PERSON)["items"][0]["id"]
    assert mcp.call("read_document", person=ALEX_PERSON, id=found)["title"] == "Graphite one-to-ones"
    assert mcp.error("read_document", id=found).startswith("not_found: ")


def test_the_credentials_each_call_carries_are_the_callers_own(mcp: Mcp) -> None:
    mcp.call("list_containers")
    mcp.call("list_containers", person=ALEX_PERSON)
    assert mcp.fake.authorizations[0] != mcp.fake.authorizations[1]
    assert all(a.startswith("Basic ") for a in mcp.fake.authorizations)
