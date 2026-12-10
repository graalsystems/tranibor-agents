# SPDX-License-Identifier: Apache-2.0
"""Each member's own API user token (core ADR 0278): the header signs the call, its absence is `not linked`, and
the value is never logged. Played over HTTP as the platform calls the server, against a stubbed BoondManager."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
import structlog
from starlette.testclient import TestClient

from tranibor_boondmanager.app import build_app, configure_logging
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.engines.boond_client import JWT_HEADER_NAME, build_client_jwt
from tranibor_boondmanager.member import MEMBER_TOKEN_HEADER

BASE = "https://boond.example/api"
PLATFORM = {"Authorization": "Bearer platform-token", "Accept": "application/json, text/event-stream"}
ALICE, BOB = "alice-user-token-111", "bob-user-token-222"


@pytest.fixture
def boond() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        yield router


@pytest.fixture
def http() -> Iterator[TestClient]:
    settings = Settings(
        read_engine="api",
        base_url=BASE,
        client_token="client-token",
        client_key="client-key",
        validator_resource_id=2,
        server_token="platform-token",
    )
    with TestClient(build_app(settings)) as client:
        yield client


def _call(http: TestClient, member: str | None, tool: str = "get_person", **arguments: Any) -> dict[str, Any]:
    headers = dict(PLATFORM)
    if member is not None:
        headers[MEMBER_TOKEN_HEADER] = member
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    response = http.post("/mcp", headers=headers, json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


def _resource(boond: respx.MockRouter) -> respx.Route:
    return boond.get("/resources/7").respond(
        200, json={"data": {"id": "7", "attributes": {"firstName": "Ada", "lastName": "L", "email1": "a@x.io"}}}
    )


def _user_token_of(request: httpx.Request) -> str:
    payload = request.headers[JWT_HEADER_NAME].split(".")[1]
    return str(json.loads(base64.urlsafe_b64decode(payload + "=="))["userToken"])


def test_the_members_header_signs_the_call_to_boondmanager(http: TestClient, boond: respx.MockRouter) -> None:
    route = _resource(boond)
    assert not _call(http, ALICE, person_id="7").get("isError")
    request = route.calls.last.request
    assert request.headers[JWT_HEADER_NAME] == build_client_jwt(ALICE, "client-token", "client-key")
    assert _user_token_of(request) == ALICE


def test_two_members_never_share_a_token(http: TestClient, boond: respx.MockRouter) -> None:
    route = _resource(boond)
    _call(http, ALICE, person_id="7")
    _call(http, BOB, person_id="7")
    assert [_user_token_of(c.request) for c in route.calls] == [ALICE, BOB]


def test_without_the_header_the_call_is_not_linked_and_nothing_is_sent(
    http: TestClient, boond: respx.MockRouter
) -> None:
    route = _resource(boond)
    _call(http, ALICE, person_id="7")  # a previous member's token must not linger
    sent = len(route.calls)
    result = _call(http, None, person_id="7")
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "not linked" in text and "My account" in text and "linked accounts" in text
    assert ALICE not in text
    assert len(route.calls) == sent
    assert _call(http, "  ", person_id="7")["isError"] is True  # an empty value is no token
    assert len(route.calls) == sent


def test_the_member_token_is_not_a_setting_any_more() -> None:
    assert "user_token" not in Settings.model_fields
    settings = Settings.from_env(
        {
            "BOOND_READ_ENGINE": "api",
            "BOOND_BASE_URL": BASE,
            "BOOND_USER_TOKEN": "org-level-must-be-ignored",
            "BOOND_CLIENT_TOKEN": "c",
            "BOOND_CLIENT_KEY": "k",
            "BOOND_VALIDATOR_RESOURCE_ID": "2",
            "TRANIBOR_SERVER_TOKEN": "t",
        }
    )
    assert "org-level-must-be-ignored" not in repr(settings)


def test_the_value_is_never_logged(
    http: TestClient, boond: respx.MockRouter, capfd: pytest.CaptureFixture[str]
) -> None:
    configure_logging()
    _resource(boond)
    boond.get("/resources/9").respond(500, text=f"boom {BOB}")
    _call(http, ALICE, person_id="7")
    _call(http, BOB, person_id="9")  # an upstream error that quotes the token
    logging.getLogger("tranibor_boondmanager").warning("quoted %s", ALICE)  # a careless line is masked too
    structlog.get_logger("tranibor_boondmanager").info("quoted", value=ALICE)
    out = capfd.readouterr()
    assert ALICE not in out.out + out.err and BOB not in out.out + out.err
    assert "quoted ***" in out.out
