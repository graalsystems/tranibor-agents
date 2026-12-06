# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` (streamable HTTP) and `/healthz`, all but the health probe behind the platform's
bearer token (ADR 0094); the configuration the server refuses to start without."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from tranibor_lucca import __version__
from tranibor_lucca.app import build_app
from tranibor_lucca.config import Settings

TOKEN = "platform-token-for-tests"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
BASE = "http://lucca.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
ACCOUNT = {
    "LUCCA_URL": "https://boreal-conseil.ilucca.net",
    "LUCCA_CLIENT_ID": "client",
    "LUCCA_CLIENT_SECRET": "secret",
    "LUCCA_API_KEY": "key",
}


@pytest.fixture
def http() -> Iterator[TestClient]:
    env = {"LUCCA_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE, headers=BEARER) as client:
        yield client


def _tools_list(client: TestClient, headers: dict[str, str]) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return client.post("/mcp", headers={**MCP_HEADERS, **headers}, json=body).status_code


def test_healthz_is_open() -> None:
    env = {"LUCCA_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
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
        {"LUCCA_FAKE": "1"},
        {"LUCCA_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {**ACCOUNT, "TRANIBOR_SERVER_INSECURE_DEV": "1"},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_without_a_token(variable: str) -> None:
    settings = Settings.from_env({"LUCCA_FAKE": "1", variable: "1"})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, {}) == 200


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    settings = Settings.from_env({"LUCCA_FAKE": "1", variable: TOKEN})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, BEARER) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


def test_a_real_account_needs_its_two_credentials_and_its_address() -> None:
    with pytest.raises(ValueError, match="LUCCA_URL"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN}))
    for missing, variable in (("LUCCA_CLIENT_SECRET", "LUCCA_CLIENT_ID"), ("LUCCA_API_KEY", "LUCCA_API_KEY")):
        env = {k: v for k, v in ACCOUNT.items() if k != missing}
        with pytest.raises(ValueError, match=variable):
            build_app(Settings.from_env({**env, "TRANIBOR_SERVER_TOKEN": TOKEN}))
    settings = Settings.from_env({**ACCOUNT, "TRANIBOR_INSTANCE_NAME": "lucca-boreal"})
    assert (settings.url, settings.instance, settings.fake) == (
        "https://boreal-conseil.ilucca.net",
        "lucca-boreal",
        False,
    )
    with TestClient(build_app(Settings.from_env({**ACCOUNT, "TRANIBOR_SERVER_TOKEN": TOKEN})), base_url=BASE) as client:
        assert client.get("/healthz").json()["fake"] is False


@pytest.mark.parametrize(
    "url",
    [
        "http://boreal-conseil.ilucca.net",
        "https://boreal-conseil.ilucca.net/api",
        "https://evil.example/boreal.ilucca.net",
        "https://boreal-conseil.ilucca.net.evil.example",
        "https://ilucca.net",
    ],
)
def test_the_credentials_go_to_a_lucca_account_only(url: str) -> None:
    with pytest.raises(ValueError, match="LUCCA_URL"):
        build_app(Settings.from_env({**ACCOUNT, "LUCCA_URL": url, "TRANIBOR_SERVER_TOKEN": TOKEN}))


def test_the_token_endpoint_is_lucca_s_and_no_other() -> None:
    env = {**ACCOUNT, "LUCCA_TOKEN_URL": "https://evil.example/connect/token", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with pytest.raises(ValueError, match="LUCCA_TOKEN_URL"):
        build_app(Settings.from_env(env))


@pytest.mark.parametrize(
    "url",
    ["https://boreal.ilucca-test.net", "https://boreal.ilucca.ch", "https://boreal-dev.sandbox.eu1.luccasoftware.com"],
)
def test_test_swiss_and_sandbox_accounts_are_accepted(url: str) -> None:
    Settings.from_env({**ACCOUNT, "LUCCA_URL": url}).require_account()


def test_entities_and_leave_kinds_are_read_as_the_platform_renders_them() -> None:
    settings = Settings.from_env(
        {**ACCOUNT, "LUCCA_ENTITIES": '["1", "2", "2"]', "LUCCA_LEAVE_KINDS": '{"Congé enfant malade": "other"}'}
    )
    assert settings.entities == ("1", "2")
    assert settings.leave_kinds == {"congé enfant malade": "other"}
    assert Settings.from_env({**ACCOUNT, "LUCCA_ENTITIES": "1, 2"}).entities == ("1", "2")
    with pytest.raises(ValueError, match="LUCCA_LEAVE_KINDS"):
        Settings.from_env({**ACCOUNT, "LUCCA_LEAVE_KINDS": '{"Maladie": "medical"}'})
    with pytest.raises(ValueError, match="LUCCA_ENTITIES"):
        Settings.from_env({**ACCOUNT, "LUCCA_ENTITIES": '["1 OR 1=1"]'})
