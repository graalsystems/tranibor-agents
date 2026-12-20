# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` behind the platform's bearer token, `/healthz` open; the start-up rules."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_articles_devto import __version__
from tranibor_articles_devto.app import build_app
from tranibor_articles_devto.config import Settings

from .conftest import BASE, MCP_HEADERS, TOKEN, Mcp

PROFILE_TOOLS = {
    "get_provider",
    "list_articles",
    "get_article",
    "get_article_stats",
    "create_draft",
    "publish_article",
    "unpublish_article",
}


def test_healthz(http: TestClient) -> None:
    assert http.get("/healthz", headers={"Authorization": ""}).json() == {
        "status": "ok",
        "fake": True,
        "configured": True,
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


def test_the_tools_are_the_profile_s(mcp: Mcp) -> None:
    assert {t["name"] for t in mcp.rpc("tools/list", {})["tools"]} == PROFILE_TOOLS


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"DEVTO_FAKE": "1"},
        {"DEVTO_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {"DEVTO_FAKE": "1", "TRANIBOR_SERVER_INSECURE_DEV": "true"},
        {"TRANIBOR_SERVER_INSECURE_DEV": "1"},
        {},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("limit", ["0", "101", "x"])
def test_a_ceiling_out_of_its_bounds_refuses_to_start(limit: str) -> None:
    with pytest.raises(ValueError):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN, "DEVTO_DAILY_WRITE_LIMIT": limit})


def test_without_a_key_it_starts_and_says_what_is_missing() -> None:
    """A connector installed before its key is set answers `refused: not_configured`, and calls nothing."""
    with TestClient(build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN})), base_url=BASE) as client:
        assert client.get("/healthz").json()["configured"] is False
        mcp = Mcp(client)
        mcp.http.headers["Authorization"] = f"Bearer {TOKEN}"
        assert mcp.error("list_articles").startswith("refused: not_configured")


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_platform_only(variable: str) -> None:
    with TestClient(build_app(Settings.from_env({"DEVTO_FAKE": "1", variable: "1"})), base_url=BASE) as client:
        assert Mcp(client).call("list_articles")["total"] == 2


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    with TestClient(build_app(Settings.from_env({"DEVTO_FAKE": "1", variable: TOKEN})), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401
