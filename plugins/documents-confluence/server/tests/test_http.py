# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` behind the platform's bearer token, `/healthz` open; the start-up rules."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_documents_confluence.app import build_app
from tranibor_documents_confluence.config import Settings, site_url

from .conftest import ALEX_PERSON, BASE, MCP_HEADERS, TOKEN, Mcp, member_headers


def test_healthz(http: TestClient) -> None:
    assert http.get("/healthz", headers={"Authorization": ""}).json() == {
        "status": "ok",
        "fake": True,
        "version": "0.1.0",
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


def test_a_members_credentials_do_not_replace_the_platforms_token(http: TestClient) -> None:
    headers = {"Authorization": "", **member_headers(ALEX_PERSON)}
    assert _tools_list(http, headers) == 401


def test_the_tools_are_listed_without_a_person(mcp: Mcp) -> None:
    tools = mcp.rpc("tools/list", {})["tools"]
    assert {t["name"] for t in tools} == {"get_provider", "search_documents", "read_document", "list_containers"}
    for tool in tools:
        assert tool["outputSchema"]["properties"], tool["name"]


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"DOCUMENTS_CONFLUENCE_FAKE": "1"},
        {"DOCUMENTS_CONFLUENCE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {"DOCUMENTS_CONFLUENCE_FAKE": "1", "TRANIBOR_SERVER_INSECURE_DEV": "true"},
        {"TRANIBOR_SERVER_INSECURE_DEV": "1"},
        {},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_site_only_and_still_needs_a_person(variable: str) -> None:
    app = build_app(Settings.from_env({"DOCUMENTS_CONFLUENCE_FAKE": "1", variable: "1"}))
    with TestClient(app, base_url=BASE) as client:
        mcp = Mcp(client)
        assert mcp.call("list_containers")["items"]
        assert mcp.error("list_containers", person=None).startswith("identity_unavailable: ")


def test_a_real_site_needs_its_address_and_nothing_else() -> None:
    with pytest.raises(ValueError, match="DOCUMENTS_CONFLUENCE_BASE_URL"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN}))
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, "DOCUMENTS_CONFLUENCE_BASE_URL": "https://contoso.atlassian.net"}
    with TestClient(build_app(Settings.from_env(env))) as client:
        assert client.get("/healthz").json()["fake"] is False


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    env = {"DOCUMENTS_CONFLUENCE_FAKE": "1", variable: TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


def test_the_current_core_s_variable_wins_over_an_older_core_s() -> None:
    env = {"DOCUMENTS_CONFLUENCE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, "CHOREGOS_SERVER_TOKEN": "stale"}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": "Bearer stale"}) == 401


@pytest.mark.parametrize(
    ("given", "normalized"),
    [
        ("https://contoso.atlassian.net", "https://contoso.atlassian.net/wiki"),
        ("https://contoso.atlassian.net/", "https://contoso.atlassian.net/wiki"),
        ("https://contoso.atlassian.net/wiki", "https://contoso.atlassian.net/wiki"),
        ("https://Contoso.Atlassian.net/wiki/", "https://contoso.atlassian.net/wiki"),
    ],
)
def test_the_site_address_is_normalized(given: str, normalized: str) -> None:
    assert site_url(given) == normalized


@pytest.mark.parametrize(
    "given",
    [
        "http://contoso.atlassian.net",
        "https://contoso.atlassian.net:8443",
        "https://user@contoso.atlassian.net",
        "https://contoso.atlassian.net/other",
        "https://contoso.atlassian.net/wiki?x=1",
        "https://contoso.atlassian.net.evil.example",
        "https://evil.example/contoso.atlassian.net",
        "https://atlassian.net",
        "https://127.0.0.1/wiki",
        "contoso.atlassian.net",
        "",
    ],
)
def test_an_address_that_is_not_a_confluence_cloud_site_is_refused(given: str) -> None:
    with pytest.raises(ValueError, match="Confluence Cloud site"):
        site_url(given)
