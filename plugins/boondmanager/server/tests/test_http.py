# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` (streamable HTTP) and `/healthz`, all but the health probe behind the platform's
bearer token (ADR 0094); the configuration the server refuses to start without."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from tranibor_boondmanager import __version__
from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import Settings

TOKEN = "platform-token-for-tests"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
BASE = "http://boondmanager.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
ACCOUNT = {
    "BOONDMANAGER_USER_TOKEN": "user-token-for-tests",
    "BOONDMANAGER_CLIENT_TOKEN": "client-token-for-tests",
    "BOONDMANAGER_CLIENT_KEY": "client-key-for-tests",
}


@pytest.fixture
def http() -> Iterator[TestClient]:
    env = {"BOONDMANAGER_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE, headers=BEARER) as client:
        yield client


def _tools_list(client: TestClient, headers: dict[str, str]) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return client.post("/mcp", headers={**MCP_HEADERS, **headers}, json=body).status_code


def test_healthz_is_open() -> None:
    env = {"BOONDMANAGER_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE) as client:
        assert client.get("/healthz").json() == {"status": "ok", "fake": True, "version": __version__}


@pytest.mark.parametrize(
    "authorization",
    ["", f"Bearer {TOKEN}x", f"Bearer {TOKEN[:-1]}", f"bearer{TOKEN}", TOKEN, "Basic dTpw", "Bearer "],
)
def test_mcp_without_the_platform_token_is_refused(http: TestClient, authorization: str) -> None:
    assert _tools_list(http, {"Authorization": authorization}) == 401


def test_mcp_with_the_platform_token_answers(http: TestClient) -> None:
    assert _tools_list(http, {}) == 200


def test_the_server_refuses_to_start_without_a_token() -> None:
    for env in (
        {"BOONDMANAGER_FAKE": "1"},
        {"BOONDMANAGER_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {**ACCOUNT, "TRANIBOR_SERVER_INSECURE_DEV": "1"},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_without_a_token(variable: str) -> None:
    settings = Settings.from_env({"BOONDMANAGER_FAKE": "1", variable: "1"})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, {}) == 200


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    settings = Settings.from_env({"BOONDMANAGER_FAKE": "1", variable: TOKEN})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, BEARER) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


@pytest.mark.parametrize("missing", sorted(ACCOUNT))
def test_a_real_account_needs_its_three_credentials(missing: str) -> None:
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, **{k: v for k, v in ACCOUNT.items() if k != missing}}
    with pytest.raises(ValueError, match=missing):
        build_app(Settings.from_env(env))


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("BOONDMANAGER_URL", "http://ui.boondmanager.com/api", "BOONDMANAGER_URL"),
        ("BOONDMANAGER_URL", "https://boond.attacker.example/api", "BOONDMANAGER_URL"),
        ("BOONDMANAGER_URL", "https://ui.boondmanager.com/other", "BOONDMANAGER_URL"),
        ("BOONDMANAGER_ENTITIES", "1,Paris", "not an agency id"),
        ("BOONDMANAGER_TAX_RATE_ID", "20%", "BOONDMANAGER_TAX_RATE_ID"),
    ],
)
def test_a_configuration_that_could_reach_elsewhere_or_mean_something_else_is_refused(
    variable: str, value: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        Settings.from_env({**ACCOUNT, variable: value})


def test_a_real_configuration_is_read_as_typed() -> None:
    env = {**ACCOUNT, "BOONDMANAGER_ENTITIES": " 2, 1,2 ", "BOONDMANAGER_TAX_RATE_ID": "3"}
    settings = Settings.from_env(env)
    assert (settings.entities, settings.tax_rate_id, settings.fake) == (("2", "1"), 3, False)
    assert settings.url == "https://ui.boondmanager.com/api"
    assert Settings.from_env(ACCOUNT).tax_rate_id is None
