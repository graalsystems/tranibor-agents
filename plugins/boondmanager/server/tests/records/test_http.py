# SPDX-License-Identifier: Apache-2.0
"""The server as the platform calls it, over HTTP: the bearer, the member's token, their identity, the budget, and
what a failure of BoondManager becomes."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from starlette.testclient import TestClient

from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.errors import RateLimited
from tranibor_boondmanager.member import MEMBER_EMAIL_HEADER, MEMBER_TOKEN_HEADER
from tranibor_boondmanager.records.client import JWT_HEADER_NAME
from tranibor_boondmanager.records.documents import MAX_READ
from tranibor_boondmanager.records.registry import FAMILIES, WRITABLE

BASE = "https://boond.example/api"
ENV = {
    "BOOND_BASE_URL": BASE,
    "BOOND_CLIENT_TOKEN": "client-token",
    "BOOND_CLIENT_KEY": "client-key",
    "TRANIBOR_SERVER_TOKEN": "platform-token",
    "BOOND_CONFIRM_ARGUMENT": "confirm",
    "BOOND_VERIFY_MEMBER_IDENTITY": "true",
}
PLATFORM = {"Authorization": "Bearer platform-token", "Accept": "application/json, text/event-stream"}
ALICE, ALICE_MAIL = "alice-user-token-111", "alice@northwind.example"  # gitleaks:allow
COMPANY = {"id": "7", "type": "company", "attributes": {"name": "Contoso", "town": ""}, "relationships": {}}
CHANGE = {"record_type": "company", "changes": [{"id": "7", "set": {"town": "Lyon"}}]}


@pytest.fixture
def boond() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        router.get("/application/current-user").respond(
            json={"data": {"attributes": {"login": "ALICE@northwind.example", "userToken": ALICE}}}
        )
        router.get("/application/dictionary").respond(json={"data": {"setting": {}}})
        router.get("/companies/7/information").respond(json={"data": COMPANY})
        yield router


def app(**env: str) -> Any:
    return build_app(Settings.from_env({**ENV, "BOOND_WRITABLE_RECORD_TYPES": "company", **env}))


def call(
    http: TestClient, tool: str, arguments: dict[str, Any], token: str | None = ALICE, email: str | None = ALICE_MAIL
) -> tuple[bool, str]:
    headers = {
        **PLATFORM,
        **({MEMBER_TOKEN_HEADER: token} if token else {}),
        **({MEMBER_EMAIL_HEADER: email} if email else {}),
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    response = http.post("/mcp", headers=headers, json=body)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    return bool(result.get("isError")), " ".join(part.get("text", "") for part in result["content"])


def test_only_the_probe_is_open_and_it_shows_the_count() -> None:
    with TestClient(app()) as http:
        assert http.get("/healthz").json()["calls"]["used"] == 0
        assert http.post("/mcp", json={}).status_code == 401
        assert http.post("/mcp", json={}, headers={"Authorization": "Bearer other"}).status_code == 401


def test_a_call_is_signed_with_the_members_own_token(boond: respx.MockRouter) -> None:
    with TestClient(app()) as http:
        failed, text = call(http, "get_record", {"record_type": "company", "id": "7"})
    assert not failed and "Contoso" in text and ALICE not in text
    signed = next(c.request for c in boond.calls if c.request.url.path.endswith("/information"))
    payload = signed.headers[JWT_HEADER_NAME].split(".")[1]
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert decoded == {"userToken": ALICE, "clientToken": "client-token"}


@pytest.mark.parametrize("tool", ["get_dictionary", "search_records", "update_records"])
def test_a_call_for_no_one_reaches_nothing(boond: respx.MockRouter, tool: str) -> None:
    given: dict[str, dict[str, Any]] = {
        "get_dictionary": {},
        "search_records": {"record_type": "company"},
        "update_records": CHANGE,
    }
    with TestClient(app()) as http:
        failed, text = call(http, tool, given[tool], token=None)
    assert failed and "not linked" in text and not boond.calls


def test_the_lists_already_read_are_not_given_to_a_call_for_no_one(boond: respx.MockRouter) -> None:
    with TestClient(app()) as http:
        assert not call(http, "get_dictionary", {})[0]
        assert "not linked" in call(http, "get_dictionary", {}, token=None)[1]


def test_a_colleagues_token_and_a_missing_address_are_refused(boond: respx.MockRouter) -> None:
    with TestClient(app()) as http:
        failed, text = call(http, "update_records", CHANGE, email="bob@northwind.example")
        assert failed and "another BoondManager account" in text and ALICE_MAIL not in text and ALICE not in text
        failed, text = call(http, "update_records", CHANGE, email=None)
        assert failed and "ADR 0339" in text
    assert [c.request.url.path for c in boond.calls] == ["/api/application/current-user"]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (httpx.Response(422, json={"errors": [{"detail": "Wrong attribute"}]}), "refused the PUT"),
        (httpx.Response(403), "refused the call (403)"),
        (httpx.Response(429), "429"),
        (httpx.Response(302, headers={"Location": "https://elsewhere.example"}), "answered 302"),
        (httpx.ReadTimeout("slow"), "may have been applied"),
        (httpx.Response(500, text="oops"), "answered 500"),
    ],
)
def test_a_write_that_fails_is_told_and_never_sent_again(boond: respx.MockRouter, answer: Any, said: str) -> None:
    put = boond.put("/companies/7/information").mock(side_effect=[answer])
    with TestClient(app()) as http:
        failed, text = call(http, "update_records", CHANGE)
    assert failed and said in text and put.call_count == 1


def test_a_batch_beyond_the_budget_sends_no_write(boond: respx.MockRouter) -> None:
    put = boond.put("/companies/7/information").respond(json={"data": COMPANY})
    with TestClient(app(BOOND_DAILY_CALL_LIMIT="3")) as http:
        failed, text = call(http, "update_records", CHANGE)  # identity 1, dictionary 1, then 2 needed and 1 left
    assert failed and "rate_limited" in text and "nothing was sent" in text and not put.called


def test_nothing_is_opened_to_writing_by_default(boond: respx.MockRouter) -> None:
    settings = Settings.from_env(ENV)
    assert settings.writable_record_types == () and settings.allow_delete is False
    assert settings.sensitive_data == ()
    assert settings.serve_pay_variables is True
    with TestClient(build_app(settings)) as http:
        failed, text = call(http, "update_records", CHANGE)
    assert failed and "has not opened" in text


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"BOOND_BASE_URL": "http://boond.example/api"}, "https"),
        ({"BOOND_BASE_URL": "https://u:p@boond.example/api"}, "credential"),
        ({"BOOND_CLIENT_KEY": ""}, "BOOND_CLIENT_KEY"),
        ({"BOOND_DAILY_CALL_LIMIT": "2000"}, "BOOND_DAILY_CALL_LIMIT"),
        ({"BOOND_DAILY_CALL_LIMIT": "many"}, "BOOND_DAILY_CALL_LIMIT"),
        ({"BOOND_DAILY_CALL_SHARE_PER_PERSON": "101"}, "percentage"),
        ({"BOOND_WRITABLE_RECORD_TYPES": "company,agency"}, "agency cannot be opened"),
        ({"BOOND_WRITABLE_RECORD_TYPES": "company,contract"}, "contract needs pay in BOOND_SENSITIVE_DATA"),
        ({"BOOND_SENSITIVE_DATA": "pay,bank"}, "bank cannot be opened"),
        ({"BOOND_ALLOW_DELETE": "maybe"}, "BOOND_ALLOW_DELETE"),
        ({"BOOND_WRITABLE_RECORD_TYPES": "company", "BOOND_CONFIRM_ARGUMENT": ""}, "needs `confirm_argument`"),
        (
            {"BOOND_WRITABLE_RECORD_TYPES": "company", "BOOND_VERIFY_MEMBER_IDENTITY": ""},
            "needs `verify_member_identity`",
        ),
    ],
)
def test_a_bad_configuration_refuses_to_start(change: dict[str, str], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        Settings.from_env({**ENV, **change})


def test_a_server_without_the_platforms_token_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
        build_app(Settings.from_env({**ENV, "TRANIBOR_SERVER_TOKEN": ""}))
    with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
        build_app(Settings.from_env({"BOOND_FAKE": "1"}))


def test_a_server_that_only_reads_needs_no_confirm_argument() -> None:
    assert Settings.from_env({**ENV, "BOOND_CONFIRM_ARGUMENT": ""}).writable_record_types == ()


def test_the_list_of_writable_types_is_read_with_its_blanks() -> None:
    listed = Settings.from_env({**ENV, "BOOND_WRITABLE_RECORD_TYPES": " contact, company ,contact"})
    assert listed.writable_record_types == ("contact", "company")
    every = Settings.from_env(
        {**ENV, "BOOND_WRITABLE_RECORD_TYPES": ",".join(WRITABLE), "BOOND_SENSITIVE_DATA": ", ".join(FAMILIES)}
    )
    assert every.writable_record_types == WRITABLE


def test_the_count_survives_a_restart_and_says_what_is_left(tmp_path: Path) -> None:
    path = str(tmp_path / "calls.json")
    counter = CallCounter(4, path, share=50, today=lambda: "2026-12-24")
    counter.reserve("a")
    assert (counter.left("a"), counter.left("b")) == (1, 2)
    counter.reserve("a")
    with pytest.raises(RateLimited):
        counter.reserve("a")
    assert CallCounter(4, path, share=50, today=lambda: "2026-12-24").left("b") == 2


def test_a_file_is_downloaded_whole_under_its_name_and_no_larger(boond: respx.MockRouter) -> None:
    held = {"content-disposition": 'attachment; filename="my%20notes.txt"', "content-type": "text/plain"}
    boond.get("/documents/3").respond(content=b"Hello", headers=held)
    boond.get("/documents/4").respond(html="<html>home</html>")
    boond.get("/documents/5").respond(content=b"x" * (MAX_READ + 1), headers=held)
    with TestClient(app(BOOND_SENSITIVE_DATA="documents")) as http:
        failed, text = call(http, "read_document", {"document_id": "3"})
        assert not failed and "Hello" in text and "my notes.txt" in text
        assert "not_found: document 4" in call(http, "read_document", {"document_id": "4"})[1]
        assert "is over 10 MB" in call(http, "read_document", {"document_id": "5"})[1]


def test_a_file_is_sent_as_a_form_and_the_account_never_shows_its_token(boond: respx.MockRouter) -> None:
    sent = boond.post("/documents").respond(json={"data": {"id": "9", "type": "document"}})
    given = {"record_type": "company", "id": "7", "file_name": "minutes.md", "text": "# Minutes"}
    with TestClient(app(BOOND_SENSITIVE_DATA="documents", BOOND_WRITABLE_RECORD_TYPES="company")) as http:
        failed, text = call(http, "attach_document", given)
        assert not failed and '"9"' in text
        assert ALICE not in call(http, "get_my_account", {})[1]
    body = sent.calls.last.request.content.decode()
    assert all(part in body for part in ('name="parentType"', "company", 'filename="minutes.md"', "# Minutes"))


def test_every_tool_spends_the_same_budget(boond: respx.MockRouter) -> None:
    boond.get("/resources/7").respond(json={"data": {"id": "7", "attributes": {"firstName": "Ada", "lastName": "L"}}})
    with TestClient(app()) as http:
        assert not call(http, "get_record", {"record_type": "company", "id": "7"})[0]
        spent = http.get("/healthz").json()["calls"]["used"]
        assert not call(http, "get_person", {"person_id": "7"})[0]
        assert http.get("/healthz").json()["calls"]["used"] > spent
    owner = [c for c in boond.calls if c.request.url.path.endswith("/current-user")]
    assert len(owner) == 1  # whose token it is was asked once for both


def test_pay_variables_stay_closed_when_the_administrator_says_so(boond: respx.MockRouter) -> None:
    with TestClient(app(BOOND_SERVE_PAY_VARIABLES="false")) as http:
        failed, text = call(http, "list_pay_variables", {"period": "2026-11"})
    assert failed and "has not opened pay variables" in text
    assert not [c for c in boond.calls if "/resources" in c.request.url.path]
