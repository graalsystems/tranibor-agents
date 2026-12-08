# SPDX-License-Identifier: Apache-2.0
"""The call ceiling and the settings the administrator's form feeds."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.errors import RateLimited

ENV = {
    "BOOND_READ_ENGINE": "api",
    "BOOND_BASE_URL": "https://ui.boondmanager.example/api",
    "BOOND_USER_TOKEN": "u",
    "BOOND_CLIENT_TOKEN": "c",
    "BOOND_CLIENT_KEY": "k",
    "BOOND_VALIDATOR_RESOURCE_ID": "7",
    "TRANIBOR_SERVER_TOKEN": "t",
}


def test_the_counter_stops_at_its_limit_and_sends_nothing_past_it() -> None:
    counter = CallCounter(3)
    assert [counter.reserve() for _ in range(3)] == [1, 2, 3]
    with pytest.raises(RateLimited, match="3 of 3"):
        counter.reserve()
    assert counter.used == 3


def test_the_day_is_utc_and_a_new_day_starts_at_zero() -> None:
    day = ["2026-12-06"]
    counter = CallCounter(1, today=lambda: day[0])
    counter.reserve()
    with pytest.raises(RateLimited):
        counter.reserve()
    day[0] = "2026-12-07"
    assert counter.reserve() == 1 and counter.snapshot() == {"day": "2026-12-07", "used": 1, "limit": 1}


def test_a_persisted_count_survives_a_restart_but_only_within_its_day(tmp_path: Path) -> None:
    path = str(tmp_path / "calls.json")
    first = CallCounter(5, path, today=lambda: "2026-12-06")
    first.reserve()
    first.reserve()
    assert CallCounter(5, path, today=lambda: "2026-12-06").used == 2
    assert CallCounter(5, path, today=lambda: "2026-12-07").used == 0


def test_a_limit_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        CallCounter(0)


@pytest.mark.parametrize("limit", ["0", "2000", "-1", "many"])
def test_the_settings_refuse_a_limit_the_budget_does_not_allow(limit: str) -> None:
    with pytest.raises(ValueError, match="BOOND_DAILY_CALL_LIMIT"):
        Settings.from_env({**ENV, "BOOND_DAILY_CALL_LIMIT": limit})


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"BOOND_BASE_URL": "http://ui.boondmanager.example/api"}, "https"),
        ({"BOOND_BASE_URL": "https://user:pw@ui.boondmanager.example/api"}, "credential"),
        ({"BOOND_USER_TOKEN": ""}, "BOOND_USER_TOKEN"),
        ({"BOOND_READ_ENGINE": "graphql"}, "BOOND_READ_ENGINE"),
        ({"BOOND_VALIDATOR_RESOURCE_ID": "abc"}, "BOOND_VALIDATOR_RESOURCE_ID"),
    ],
)
def test_a_bad_configuration_refuses_to_start_and_says_which_field(change: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Settings.from_env({**ENV, **change})


def test_the_postgres_engine_needs_the_whole_mirror_and_builds_its_dsn_without_leaking_it() -> None:
    env = {**ENV, "BOOND_READ_ENGINE": "postgres"}
    with pytest.raises(ValueError, match="BOOND_POSTGRES_URL"):
        Settings.from_env(env)
    full = {
        **env,
        "BOOND_POSTGRES_URL": "http://mirror.internal:5432",
        "BOOND_POSTGRES_DATABASE": "boond",
        "BOOND_POSTGRES_USER": "reader",
        "BOOND_POSTGRES_PASSWORD": "p@ss/word",
    }
    settings = Settings.from_env(full)
    assert settings.postgres_dsn is not None
    assert settings.postgres_dsn.get_secret_value() == "postgresql://reader:p%40ss%2Fword@mirror.internal:5432/boond"
    assert "p@ss" not in repr(settings) and "p%40ss" not in repr(settings)


def test_a_server_without_a_token_refuses_to_start_unless_it_is_the_fake() -> None:
    env = {k: v for k, v in ENV.items() if k != "TRANIBOR_SERVER_TOKEN"}
    with pytest.raises(ValueError, match="TRANIBOR_SERVER_TOKEN"):
        build_app(Settings.from_env(env))


def test_healthz_is_open_and_the_mcp_path_needs_the_token_and_the_count_is_shown() -> None:
    app = build_app(Settings.from_env(ENV))
    with TestClient(app) as client:
        health = client.get("/healthz").json()
        assert health["status"] == "ok" and health["fake"] is False
        assert health["calls"]["used"] == 0 and health["calls"]["limit"] == 1000
        assert client.post("/mcp", json={}).status_code == 401
        assert client.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
