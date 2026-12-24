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
    "BOOND_BASE_URL": "https://ui.boondmanager.example/api",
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
        ({"BOOND_VALIDATOR_RESOURCE_ID": "abc"}, "BOOND_VALIDATOR_RESOURCE_ID"),
        ({"BOOND_VALIDATOR_RESOURCE_ID": "0"}, "BOOND_VALIDATOR_RESOURCE_ID"),
    ],
)
def test_a_bad_configuration_refuses_to_start_and_says_which_field(change: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Settings.from_env({**ENV, **change})


def test_the_validator_is_optional() -> None:
    env = {k: v for k, v in ENV.items() if k != "BOOND_VALIDATOR_RESOURCE_ID"}
    assert Settings.from_env(env).validator_resource_id is None
    assert Settings.from_env({**env, "BOOND_VALIDATOR_RESOURCE_ID": ""}).validator_resource_id is None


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


def test_the_state_maps_default_to_the_measured_codes_and_a_setting_replaces_them() -> None:
    env = {"BOOND_FAKE": "1", "TRANIBOR_SERVER_TOKEN": "t"}
    measured = Settings.from_env(env)
    assert measured.invoice_states[2] == "issued" and measured.invoice_states[3] == "paid"
    assert measured.order_states == {0: "closed", 1: "active"}
    own = Settings.from_env(
        {**env, "BOOND_INVOICE_STATES": '{"0": "draft", "5": "paid"}', "BOOND_ORDER_STATES": '{"2": "active"}'}
    )
    assert own.invoice_states == {0: "draft", 5: "paid"} and own.order_states == {2: "active"}


@pytest.mark.parametrize("bad", ['{"0": "unpaid"}', '{"x": "paid"}', "{}", "[0]", "not json"])
def test_a_state_map_the_profile_cannot_say_is_refused_at_start(bad: str) -> None:
    with pytest.raises(ValueError, match="BOOND_INVOICE_STATES"):
        Settings.from_env({"BOOND_FAKE": "1", "TRANIBOR_SERVER_TOKEN": "t", "BOOND_INVOICE_STATES": bad})


def test_one_person_cannot_spend_the_others_calls(tmp_path: Path) -> None:
    path = str(tmp_path / "calls.json")
    counter = CallCounter(10, path, share=30)
    for _ in range(3):
        counter.reserve("first")
    with pytest.raises(RateLimited, match="your share"):
        counter.reserve("first")
    assert counter.used == 3, "a refused call is not counted"
    assert counter.reserve("second") == 4
    assert counter.snapshot()["per_person"] == 3
    with pytest.raises(RateLimited, match="your share"):
        CallCounter(10, path, share=30).reserve("first")  # the share survives a restart with the count


def test_the_share_starts_again_the_next_day() -> None:
    day = ["2026-12-07"]
    counter = CallCounter(2, today=lambda: day[0], share=50)
    counter.reserve("first")
    day[0] = "2026-12-08"
    assert counter.reserve("first") == 1
