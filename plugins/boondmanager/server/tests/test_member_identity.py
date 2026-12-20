# SPDX-License-Identifier: Apache-2.0
"""The option `verify_member_identity` (core ADR 0339): a member's user token must belong to the person the call
is made for. Played over HTTP as the platform calls the server, against a stubbed BoondManager."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import respx
from pydantic import SecretStr
from starlette.testclient import TestClient

from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.errors import NotLinked
from tranibor_boondmanager.identity import IdentityCheck, NotYours
from tranibor_boondmanager.member import MEMBER_EMAIL_HEADER, MEMBER_TOKEN_HEADER, acting_with

BASE = "https://boond.example/api"
PLATFORM = {"Authorization": "Bearer platform-token", "Accept": "application/json, text/event-stream"}
ALICE = "alice-user-token-111"  # gitleaks:allow
ALICE_MAIL = "alice@northwind.example"


def _settings(verify: bool) -> Settings:
    return Settings(
        base_url=BASE,
        client_token="client-token",
        client_key="client-key",
        server_token="platform-token",
        verify_member_identity=verify,
    )


@pytest.fixture
def boond() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        yield router


def _owner(boond: respx.MockRouter, login: str = ALICE_MAIL, email1: str | None = ALICE_MAIL) -> respx.Route:
    # The real answer holds the token itself: the server must never let it out.
    attributes: dict[str, Any] = {"firstName": "Alice", "lastName": "N", "login": login, "userToken": ALICE}
    if email1 is not None:
        attributes["email1"] = email1
    return boond.get("/application/current-user").respond(
        200, json={"data": {"id": "12", "type": "currentuser", "attributes": attributes}}
    )


def _resource(boond: respx.MockRouter) -> respx.Route:
    return boond.get("/resources/7").respond(
        200, json={"data": {"id": "7", "attributes": {"firstName": "Ada", "lastName": "L", "email1": "a@x.io"}}}
    )


def _call(http: TestClient, token: str | None, email: str | None) -> dict[str, Any]:
    headers = dict(PLATFORM)
    if token is not None:
        headers[MEMBER_TOKEN_HEADER] = token
    if email is not None:
        headers[MEMBER_EMAIL_HEADER] = email
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_person", "arguments": {"person_id": "7"}},
    }
    response = http.post("/mcp", headers=headers, json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


def _text(result: dict[str, Any]) -> str:
    return " ".join(part.get("text", "") for part in result.get("content", []))


def test_off_by_default_nothing_is_asked_and_the_address_is_ignored(boond: respx.MockRouter) -> None:
    assert Settings.from_env({"BOOND_FAKE": "1"}).verify_member_identity is False
    owner, resource = _owner(boond, login="someone@else.example", email1=None), _resource(boond)
    with TestClient(build_app(_settings(verify=False))) as http:
        assert not _call(http, ALICE, ALICE_MAIL).get("isError")
    assert not owner.called, "the option off costs no call"
    assert resource.called


def test_the_persons_own_token_passes_and_is_asked_once(boond: respx.MockRouter) -> None:
    owner, resource = _owner(boond, login="ALICE@northwind.example", email1=None), _resource(boond)
    with TestClient(build_app(_settings(verify=True))) as http:
        assert not _call(http, ALICE, ALICE_MAIL).get("isError"), "the login matches, case ignored"
        assert not _call(http, ALICE, ALICE_MAIL).get("isError")
    assert owner.call_count == 1, "the owner of a token is kept, not asked on every call"
    assert resource.call_count == 2


def test_a_colleagues_token_is_refused_before_it_reaches_anything(boond: respx.MockRouter) -> None:
    owner, resource = _owner(boond), _resource(boond)
    with TestClient(build_app(_settings(verify=True))) as http:
        result = _call(http, ALICE, "bob@northwind.example")
    assert result.get("isError")
    text = _text(result)
    assert "not linked" in text and "another BoondManager account" in text and "bob@northwind.example" in text
    assert ALICE_MAIL not in text, "the colleague's account is not named"
    assert ALICE not in text, "the token the answer holds never leaves"
    assert owner.called and not resource.called


def test_without_the_persons_address_the_call_is_refused(boond: respx.MockRouter) -> None:
    owner, resource = _owner(boond), _resource(boond)
    with TestClient(build_app(_settings(verify=True))) as http:
        result = _call(http, ALICE, None)
    assert result.get("isError") and "ADR 0339" in _text(result)
    assert not owner.called and not resource.called


def test_without_a_token_the_call_is_not_linked_as_before(boond: respx.MockRouter) -> None:
    owner, resource = _owner(boond), _resource(boond)
    with TestClient(build_app(_settings(verify=True))) as http:
        result = _call(http, None, ALICE_MAIL)
    assert result.get("isError") and "not linked" in _text(result)
    assert not owner.called and not resource.called


class _Client:
    def __init__(self, owner: str) -> None:
        self.owner = owner
        self.calls = 0

    async def get(self, path: str) -> dict[str, Any]:
        self.calls += 1
        return {"data": {"attributes": {"login": self.owner, "email1": self.owner}}}


async def test_the_owner_is_asked_again_after_its_time() -> None:
    now = [0.0]
    client = _Client(ALICE_MAIL)
    check = IdentityCheck(client, ttl=60, clock=lambda: now[0])
    with acting_with(SecretStr(ALICE)):
        await check.verify(ALICE_MAIL)
        now[0] = 59
        await check.verify(ALICE_MAIL)
        assert client.calls == 1
        now[0] = 61
        client.owner = "bob@northwind.example"  # the token now signs for someone else
        with pytest.raises(NotYours):
            await check.verify(ALICE_MAIL)
        assert client.calls == 2
        with pytest.raises(NotLinked):
            await check.verify("")


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("1", True), ("false", False), ("", False)])
def test_the_option_reads_the_platforms_boolean(raw: str, expected: bool) -> None:
    env = {"BOOND_FAKE": "1", "BOOND_VERIFY_MEMBER_IDENTITY": raw}
    assert Settings.from_env(env).verify_member_identity is expected


def test_a_value_that_is_not_a_boolean_is_refused() -> None:
    with pytest.raises(ValueError, match="BOOND_VERIFY_MEMBER_IDENTITY"):
        Settings.from_env({"BOOND_FAKE": "1", "BOOND_VERIFY_MEMBER_IDENTITY": "maybe"})
