# SPDX-License-Identifier: Apache-2.0
"""The HTTP surface: `/mcp` (streamable HTTP) and `/healthz`, all but the health probe behind the platform's
bearer token (ADR 0094); the configuration the server refuses to start without."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from tranibor_pennylane import __version__
from tranibor_pennylane.app import build_app
from tranibor_pennylane.config import Settings

TOKEN = "platform-token-for-tests"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
BASE = "http://pennylane.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
ACCOUNT = {"PENNYLANE_API_TOKEN": "api-token-for-tests"}


@pytest.fixture
def http() -> Iterator[TestClient]:
    env = {"PENNYLANE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), base_url=BASE, headers=BEARER) as client:
        yield client


def _tools_list(client: TestClient, headers: dict[str, str]) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return client.post("/mcp", headers={**MCP_HEADERS, **headers}, json=body).status_code


def test_healthz_is_open() -> None:
    env = {"PENNYLANE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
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
        {"PENNYLANE_FAKE": "1"},
        {"PENNYLANE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": ""},
        {**ACCOUNT, "TRANIBOR_SERVER_INSECURE_DEV": "1"},
    ):
        with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
            build_app(Settings.from_env(env))


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_INSECURE_DEV", "CHOREGOS_SERVER_INSECURE_DEV"])
def test_insecure_dev_runs_the_fake_without_a_token(variable: str) -> None:
    settings = Settings.from_env({"PENNYLANE_FAKE": "1", variable: "1"})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, {}) == 200


@pytest.mark.parametrize("variable", ["TRANIBOR_SERVER_TOKEN", "CHOREGOS_SERVER_TOKEN"])
def test_the_token_comes_from_the_current_core_s_variable_or_an_older_core_s(variable: str) -> None:
    settings = Settings.from_env({"PENNYLANE_FAKE": "1", variable: TOKEN})
    with TestClient(build_app(settings), base_url=BASE) as client:
        assert _tools_list(client, BEARER) == 200
        assert _tools_list(client, {"Authorization": f"Bearer {TOKEN}x"}) == 401


def test_a_real_company_needs_its_token() -> None:
    with pytest.raises(ValueError, match="PENNYLANE_API_TOKEN"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN}))
    settings = Settings.from_env({**ACCOUNT, "TRANIBOR_INSTANCE_NAME": "pennylane-fr"})
    assert (settings.url, settings.instance, settings.fake) == (
        "https://app.pennylane.com/api/external/v2",
        "pennylane-fr",
        False,
    )
