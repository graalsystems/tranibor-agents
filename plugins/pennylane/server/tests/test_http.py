# SPDX-License-Identifier: Apache-2.0
"""The HTTP face: the platform's bearer token, the health probe, and what the server refuses to start without."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from tranibor_pennylane.app import build_app
from tranibor_pennylane.config import Settings

from .conftest import TOKEN

API_TOKEN = "pennylane-token-for-tests-only"  # gitleaks:allow - a fixture, accepted by nothing real


def settings(**env: str) -> Settings:
    return Settings.from_env({"PENNYLANE_FAKE": "1", **env})


def test_every_path_but_the_health_probe_needs_the_platforms_bearer_token() -> None:
    with TestClient(build_app(settings(TRANIBOR_SERVER_TOKEN=TOKEN))) as client:
        assert client.get("/healthz").json() == {"status": "ok", "fake": True, "version": "0.1.0"}
        assert client.post("/mcp", json={}).status_code == 401
        assert client.post("/mcp", json={}, headers={"Authorization": "Bearer nope"}).status_code == 401
        assert client.post("/mcp", json={}, headers={"Authorization": f"Bearer {TOKEN}"}).status_code != 401


def test_a_bank_detail_without_the_platforms_token_is_still_unauthorised_first() -> None:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "list_suppliers", "arguments": {"iban": "x"}},
    }
    with TestClient(build_app(settings(TRANIBOR_SERVER_TOKEN=TOKEN))) as client:
        assert client.post("/mcp", json=body).status_code == 401


def test_the_server_reads_the_token_under_the_older_cores_name_when_the_new_one_is_absent() -> None:
    assert settings(CHOREGOS_SERVER_TOKEN="old").require_server_token().get_secret_value() == "old"  # type: ignore[union-attr]
    assert (
        settings(CHOREGOS_SERVER_TOKEN="old", TRANIBOR_SERVER_TOKEN="new").require_server_token().get_secret_value()
        == "new"
    )  # type: ignore[union-attr]


def test_it_refuses_to_start_without_the_platforms_token() -> None:
    with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
        build_app(settings())


def test_only_the_fake_with_insecure_dev_said_explicitly_runs_without_it() -> None:
    build_app(settings(TRANIBOR_SERVER_INSECURE_DEV="1"))
    with pytest.raises(ValueError, match="PENNYLANE_API_TOKEN"):
        Settings.from_env({"TRANIBOR_SERVER_INSECURE_DEV": "1"})
    with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
        build_app(Settings.from_env({"PENNYLANE_API_TOKEN": API_TOKEN, "TRANIBOR_SERVER_INSECURE_DEV": "1"}))


def test_a_real_server_needs_pennylanes_token() -> None:
    with pytest.raises(ValueError, match="PENNYLANE_API_TOKEN"):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN})
    assert Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN, "PENNYLANE_API_TOKEN": API_TOKEN}).fake is False


def test_the_pennylane_token_is_not_in_the_settings_repr() -> None:
    assert API_TOKEN not in repr(Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN, "PENNYLANE_API_TOKEN": API_TOKEN}))


@pytest.mark.parametrize("pages", ["0", "501", "many"])
def test_the_scan_cap_is_a_number_from_1_to_500(pages: str) -> None:
    with pytest.raises(ValueError, match="PENNYLANE_MAX_SCAN_PAGES"):
        settings(PENNYLANE_MAX_SCAN_PAGES=pages)
