# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` behind the platform's bearer token, `/healthz` open; the start-up rules."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_social_mastodon import __version__
from tranibor_social_mastodon.app import build_app
from tranibor_social_mastodon.config import Settings

from .conftest import BASE, MCP_HEADERS, TOKEN, Mcp

PROFILE_TOOLS = {
    "get_provider",
    "list_authors",
    "get_post",
    "list_comments",
    "get_post_stats",
    "publish_post",
    "delete_post",
}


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


def test_a_members_secrets_do_not_replace_the_platforms_token(http: TestClient) -> None:
    headers = {"Authorization": "", "X-Tranibor-Member-Secret-access-token": TOKEN}
    assert _tools_list(http, headers) == 401


def test_the_tools_are_listed_without_a_person(mcp: Mcp) -> None:
    assert {t["name"] for t in mcp.rpc("tools/list", {})["tools"]} == PROFILE_TOOLS


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"MASTODON_FAKE": "1"},
        {"MASTODON_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {"MASTODON_FAKE": "1", "TRANIBOR_SERVER_INSECURE_DEV": "true"},
        {"TRANIBOR_SERVER_INSECURE_DEV": "1", "MASTODON_INSTANCE_URL": "https://mastodon.social"},
        {"MASTODON_INSTANCE_URL": "https://mastodon.social"},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize(
    "env",
    [
        {"MASTODON_DAILY_POST_LIMIT": "0"},
        {"MASTODON_DAILY_POST_LIMIT": "x"},
        {"MASTODON_INSTANCE_URL": "http://mastodon.social"},
        {"MASTODON_INSTANCE_URL": "https://mastodon.social/api"},
        {"MASTODON_INSTANCE_URL": "https://user:pw@mastodon.social"},
    ],
)
def test_a_configuration_out_of_its_bounds_refuses_to_start(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN, **env})


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_network_only_and_still_needs_a_member(variable: str) -> None:
    app = build_app(Settings.from_env({"MASTODON_FAKE": "1", variable: "1"}))
    with TestClient(app, base_url=BASE) as client:
        mcp = Mcp(client)
        assert mcp.call("list_authors")["authors"]
        assert mcp.error("list_authors", person=None).startswith("identity_unavailable: ")


def test_a_real_instance_needs_its_address_and_nothing_else() -> None:
    with pytest.raises(ValueError, match="MASTODON_INSTANCE_URL is required"):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN})
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, "MASTODON_INSTANCE_URL": "https://mastodon.social"}
    with TestClient(build_app(Settings.from_env(env))) as client:
        assert client.get("/healthz").json()["fake"] is False


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    with TestClient(build_app(Settings.from_env({"MASTODON_FAKE": "1", variable: TOKEN})), base_url=BASE) as client:
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}"}) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401
