# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` behind the platform's bearer token, `/healthz` open; the start-up rules; a call needs
a person."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_documents_sharepoint.app import build_app, user_token
from tranibor_documents_sharepoint.config import Settings
from tranibor_documents_sharepoint.errors import Failure

from .conftest import BASE, MCP_HEADERS, TOKEN, Mcp


def test_healthz(http: TestClient) -> None:
    assert http.get("/healthz", headers={"Authorization": ""}).json() == {
        "status": "ok",
        "fake": True,
        "version": "0.2.0",
    }


def _tools_list(client: TestClient, headers: dict[str, str]) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return client.post("/mcp", headers={**MCP_HEADERS, **headers}, json=body).status_code


@pytest.mark.parametrize(
    "authorization",
    ["", f"Bearer {TOKEN}x", f"Bearer {TOKEN[:-1]}", f"bearer{TOKEN}", TOKEN, "Basic dTpw", "Bearer "],
)
def test_mcp_without_the_platform_token_is_refused(http: TestClient, authorization: str) -> None:
    assert _tools_list(http, {"Authorization": authorization}) == 401
    assert http.post("/mcp/", headers={**MCP_HEADERS, "Authorization": authorization}, json={}).status_code == 401


def test_a_persons_token_does_not_replace_the_platforms(http: TestClient) -> None:
    """The person's token reaches Graph; it never authenticates a caller to the server."""
    headers = {"Authorization": "", "X-Tranibor-User-Token": TOKEN}
    assert _tools_list(http, headers) == 401


def test_the_tools_are_listed_without_a_person(mcp: Mcp) -> None:
    """The platform discovers the tools with its own token: no person is needed to list them."""
    tools = mcp.rpc("tools/list", {})["tools"]
    assert {t["name"] for t in tools} == {"get_provider", "search_documents", "read_document", "list_containers"}
    for tool in tools:
        assert tool["outputSchema"]["properties"], tool["name"]


def test_get_provider_needs_no_person(mcp: Mcp) -> None:
    answer = mcp.call("get_provider", person=None)
    assert answer["name"] == "documents-sharepoint"
    assert {"search", "read", "acts_as_user", "read:xlsx"} <= set(answer["capabilities"])
    assert mcp.fake.calls == [], "get_provider reaches nothing"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_documents", {"query": "lighthouse"}),
        ("read_document", {"id": "sp1.YQ.Yg"}),
        ("list_containers", {}),
    ],
)
def test_a_call_without_a_persons_token_is_refused_before_anything_reaches_graph(
    mcp: Mcp, tool: str, arguments: dict[str, str]
) -> None:
    assert mcp.error(tool, person=None, **arguments).startswith("identity_unavailable: ")
    assert mcp.fake.calls == []


@pytest.mark.parametrize("token", ["", "   ", "two words", "x" * 17000, "bad\ttab"])
def test_an_unusable_persons_token_is_refused_before_anything_reaches_graph(mcp: Mcp, token: str) -> None:
    result = mcp.raw("list_containers", {}, person=token)
    assert result.get("isError")
    assert "identity_unavailable" in str(result["content"][0]["text"])
    assert mcp.fake.calls == []


def test_a_bearer_prefix_on_the_persons_token_is_tolerated(mcp: Mcp) -> None:
    assert mcp.call("list_containers", person="Bearer fake:camille.martin@example.test")["items"]


def test_the_persons_token_is_what_reaches_graph_and_the_platforms_never_does(mcp: Mcp) -> None:
    mcp.call("search_documents", person="fake:alex.durand@example.test", query="lighthouse")
    assert mcp.fake.tokens
    assert set(mcp.fake.tokens) == {"fake:alex.durand@example.test"}
    assert TOKEN not in mcp.fake.tokens


@pytest.mark.parametrize("value", [None, "", "two words", "caf\u00e9", "x" * 17000, "bad\ttab"])
def test_user_token_refuses_what_is_not_a_usable_token(value: str | None) -> None:
    with pytest.raises(Failure) as raised:
        user_token({"X-Tranibor-User-Token": value} if value is not None else {})
    assert raised.value.code == "identity_unavailable"


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"DOCUMENTS_SHAREPOINT_FAKE": "1"},
        {"DOCUMENTS_SHAREPOINT_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {"DOCUMENTS_SHAREPOINT_FAKE": "1", "TRANIBOR_SERVER_INSECURE_DEV": "true"},
        {"TRANIBOR_SERVER_INSECURE_DEV": "1"},
        {},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_tenant_only_and_still_needs_a_person(variable: str) -> None:
    app = build_app(Settings.from_env({"DOCUMENTS_SHAREPOINT_FAKE": "1", variable: "1"}))
    with TestClient(app, base_url=BASE) as client:
        mcp = Mcp(client)
        assert mcp.call("list_containers")["items"]
        assert mcp.error("list_containers", person=None).startswith("identity_unavailable: ")


def test_a_real_tenant_needs_no_configuration() -> None:
    """Nothing to configure on the server: it starts with the platform's token alone, and is not the fake."""
    with TestClient(build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN}))) as client:
        assert client.get("/healthz").json()["fake"] is False


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    env = {"DOCUMENTS_SHAREPOINT_FAKE": "1", variable: TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


def test_the_current_core_s_variable_wins_over_an_older_core_s() -> None:
    env = {"DOCUMENTS_SHAREPOINT_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, "CHOREGOS_SERVER_TOKEN": "stale"}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": "Bearer stale"}) == 401
