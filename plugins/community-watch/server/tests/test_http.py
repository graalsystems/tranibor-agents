# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` behind the platform's bearer token, `/healthz` open; the start-up rules."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_community_watch import __version__
from tranibor_community_watch.app import build_app
from tranibor_community_watch.config import Settings

from .conftest import BASE, MCP_HEADERS, TOKEN, Mcp

TOOLS = {"search_hacker_news", "get_hacker_news_thread", "github_mentions", "repository_signals"}


def test_healthz(http: TestClient) -> None:
    assert http.get("/healthz", headers={"Authorization": ""}).json() == {
        "status": "ok",
        "fake": True,
        "version": __version__,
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


def test_the_tools_are_the_four_reads(mcp: Mcp) -> None:
    assert {t["name"] for t in mcp.rpc("tools/list", {})["tools"]} == TOOLS


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"COMMUNITY_WATCH_FAKE": "1"},
        {"COMMUNITY_WATCH_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {"COMMUNITY_WATCH_FAKE": "1", "TRANIBOR_SERVER_INSECURE_DEV": "true"},
        {"TRANIBOR_SERVER_INSECURE_DEV": "1"},
        {},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("owners", ["-bad", "a,b,c,d,e,f,g,h,i,j,k", "with space"])
def test_own_organisations_out_of_bounds_refuse_to_start(owners: str) -> None:
    with pytest.raises(ValueError, match="COMMUNITY_WATCH_OWN_ORGANISATIONS"):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN, "COMMUNITY_WATCH_OWN_ORGANISATIONS": owners})


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_sources_only(variable: str) -> None:
    app = build_app(Settings.from_env({"COMMUNITY_WATCH_FAKE": "1", variable: "1"}))
    with TestClient(app, base_url=BASE) as client:
        assert Mcp(client).call("search_hacker_news", query="atlas")["hits"]


def test_real_sources_need_no_configuration() -> None:
    with TestClient(build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN}))) as client:
        assert client.get("/healthz").json()["fake"] is False


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    app = build_app(Settings.from_env({"COMMUNITY_WATCH_FAKE": "1", variable: TOKEN}))
    with TestClient(app, base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


def test_the_github_token_never_shows_in_health_or_errors(mcp: Mcp) -> None:
    from .conftest import client

    with client({"COMMUNITY_WATCH_GITHUB_TOKEN": "ghp-test-value"}) as http:
        watched = Mcp(http)
        assert "ghp-test-value" not in http.get("/healthz").text
        assert "ghp-test-value" not in watched.error("repository_signals", repositories=["nobody/nothing"])
