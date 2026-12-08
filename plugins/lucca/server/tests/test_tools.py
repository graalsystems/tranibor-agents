# SPDX-License-Identifier: Apache-2.0
"""The five tools on the fake company: what each answers, and what Lucca cannot give (`not_supported`)."""

from __future__ import annotations

import json
import time

import httpx
import pytest

from tranibor_lucca import client as client_module
from tranibor_lucca.fake import KEY, FakeLucca

from .conftest import Mcp, boot

NOVEMBER = {"from": "2026-11-01", "to": "2026-11-30"}


def test_get_provider_names_the_system_and_the_account_and_probes_the_key(mcp: Mcp) -> None:
    assert mcp.call("get_provider") == {"instance": "lucca-boreal", "provider": "Lucca", "entity": "boreal"}
    assert len(mcp.fake.requests) == 1


def test_a_revoked_key_is_said_by_get_provider(mcp: Mcp) -> None:
    mcp.fake.key = "another"
    assert mcp.error("get_provider").startswith("backend_error: Lucca refused the API key (401)")


# ── absences ──


def test_absences_are_regrouped_from_half_days_with_the_dates_inside_the_range(mcp: Mcp) -> None:
    answer = mcp.call("list_absences", **NOVEMBER)
    rows = {a["id"]: a for a in answer["absences"]}
    assert answer["total"] == 6 and answer["next_cursor"] is None
    # 101: five working days; 105 starts 2026-10-29 but only 2 and 3 November are inside the range.
    assert (rows["101"]["start_date"], rows["101"]["end_date"], rows["101"]["days"]) == (
        "2026-11-09",
        "2026-11-13",
        "5",
    )
    assert (rows["105"]["start_date"], rows["105"]["end_date"], rows["105"]["days"]) == (
        "2026-11-02",
        "2026-11-03",
        "2",
    )
    assert rows["104"]["days"] == "0.5"
    assert [a["start_date"] for a in answer["absences"]] == sorted(a["start_date"] for a in answer["absences"])


def test_kinds_come_from_the_administrators_mapping_and_states_from_the_period_logs(mcp: Mcp) -> None:
    rows = {a["id"]: a for a in mcp.call("list_absences", **NOVEMBER)["absences"]}
    assert rows["103"]["kind"] == "sick" and rows["102"]["kind"] == "time_off_in_lieu"
    assert rows["101"]["state"] == "approved" and rows["104"]["state"] == "requested"
    assert rows["106"]["state"] == "rejected"


def test_an_unmapped_leave_account_is_other_not_a_guess() -> None:
    from starlette.testclient import TestClient

    from tranibor_lucca.app import build_app
    from tranibor_lucca.config import Settings

    from .conftest import HEADERS, TOKEN, Mcp

    env = {"LUCCA_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    with TestClient(build_app(Settings.from_env(env)), headers=HEADERS) as client:
        answer = Mcp(client).call("list_absences", **NOVEMBER)
    assert {a["kind"] for a in answer["absences"]} == {"other"}


def test_cancelled_absences_are_listed_only_when_asked_for(mcp: Mcp) -> None:
    assert "107" not in {a["id"] for a in mcp.call("list_absences", **NOVEMBER)["absences"]}
    asked = mcp.call("list_absences", **NOVEMBER, state="cancelled")
    assert [(a["id"], a["state"], a["days"]) for a in asked["absences"]] == [("107", "cancelled", "1")]


def test_filters_by_person_email_kind_and_state(mcp: Mcp) -> None:
    assert [a["id"] for a in mcp.call("list_absences", **NOVEMBER, person_id="1")["absences"]] == ["105", "101"]
    assert [a["id"] for a in mcp.call("list_absences", **NOVEMBER, email="INES.ROCHER@boreal.example")["absences"]] == [
        "103"
    ]
    assert mcp.call("list_absences", **NOVEMBER, email="nobody@boreal.example")["total"] == 0
    assert [a["id"] for a in mcp.call("list_absences", **NOVEMBER, kind="sick")["absences"]] == ["103"]
    assert [a["id"] for a in mcp.call("list_absences", **NOVEMBER, state="requested")["absences"]] == ["104"]


def test_a_period_over_two_leave_accounts_is_two_absences_with_distinct_ids(mcp: Mcp) -> None:
    answer = mcp.call("list_absences", **{"from": "2026-12-21", "to": "2026-12-22"})
    assert [(a["id"], a["kind"], a["days"]) for a in answer["absences"]] == [
        ("109-1", "paid_leave", "1"),
        ("109-2", "time_off_in_lieu", "1"),
    ]


def test_a_leave_counted_in_hours_is_not_supported_never_turned_into_days(mcp: Mcp) -> None:
    error = mcp.error("list_absences", **{"from": "2026-12-01", "to": "2026-12-01"})
    assert error.startswith("not_supported: leave 110-2-2026-12-01-am is counted in hours")


def test_no_date_range_is_not_supported_because_lucca_lists_leaves_by_range_only(mcp: Mcp) -> None:
    assert mcp.error("list_absences").startswith("not_supported: Lucca lists leaves for a date range only")
    assert mcp.fake.requests == []


def test_a_range_with_one_bound_is_pushed_down_as_since_or_until(mcp: Mcp) -> None:
    assert [a["id"] for a in mcp.call("list_absences", to="2026-11-01")["absences"]] == ["108", "105"]
    queries = [dict(r.url.params)["date"] for r in mcp.fake.requests if r.url.path == "/api/v3/leaves"]
    assert queries == ["until,2026-11-01"]
    mcp.call("list_absences", **{"from": "2026-12-21"})
    assert dict(mcp.fake.requests[-1].url.params)["date"] == "since,2026-12-21"


def test_bad_arguments_are_refused_before_lucca_is_called(mcp: Mcp) -> None:
    assert mcp.error("list_absences", **{"from": "2026-11-31"}).startswith("refused: `from` is not a real date")
    assert mcp.error("list_absences", **{"from": "2026-11-30", "to": "2026-11-01"}).startswith(
        "refused: `from` is after"
    )
    assert mcp.error("list_absences", **NOVEMBER, person_id="abc").startswith("refused: `person_id`")
    assert mcp.error("list_absences", **NOVEMBER, kind="holiday").startswith("refused: `kind`")
    assert mcp.error("list_absences", **NOVEMBER, state="done").startswith("refused: `state`")
    assert mcp.error("list_absences", **NOVEMBER, limit=0).startswith("refused: `limit`")
    assert mcp.fake.requests == []


def test_no_leave_comment_and_no_medical_word_is_asked_for_or_answered(mcp: Mcp) -> None:
    answer = mcp.call("list_absences", **NOVEMBER)
    assert "comment" not in json.dumps(mcp.fake.requests[0].url.params.get("fields"))
    assert "chemotherapy" not in json.dumps(answer).lower()


# ── leave balances ──


def test_leave_balances_are_not_supported_and_nothing_is_read(mcp: Mcp) -> None:
    error = mcp.error("list_leave_balances", kind="paid_leave", as_of="2026-11-30")
    assert error.startswith("not_supported: Lucca's public API, as documented, has no read of a leave counter")
    assert mcp.fake.requests == []


def test_leave_balances_still_refuse_a_bad_argument_first(mcp: Mcp) -> None:
    assert mcp.error("list_leave_balances", as_of="soon").startswith("refused: `as_of`")


# ── movements ──


def test_movements_are_the_users_contract_dates(mcp: Mcp) -> None:
    answer = mcp.call("list_movements", **{"from": "2026-10-01", "to": "2026-11-30"})
    assert [(m["id"], m["kind"], m["effective_date"], m["person"]["name"]) for m in answer["movements"]] == [
        ("departure-4", "departure", "2026-10-31", "Malik Benali"),
        ("arrival-5", "arrival", "2026-11-03", "Sofia Marchetti"),
    ]
    assert all("contract_type" not in m and "departure_category" not in m for m in answer["movements"])


def test_movements_filter_by_kind_and_person_and_default_to_every_contract_date(mcp: Mcp) -> None:
    assert [m["kind"] for m in mcp.call("list_movements", kind="departure")["movements"]] == ["departure"]
    assert mcp.call("list_movements", kind="arrival")["total"] == 6
    assert mcp.call("list_movements", person_id="5")["total"] == 1
    assert mcp.call("list_movements", **{"from": "2027-01-01"})["total"] == 0


# ── pay variables ──


def test_pay_variables_keep_the_asked_month_and_drop_deleted_items(mcp: Mcp) -> None:
    answer = mcp.call("list_pay_variables", period="2026-11")
    assert answer["total"] == 5
    assert {v["id"] for v in answer["variables"]} == {"1", "2", "3", "4", "5"}  # 6 is deleted, 7-9 other months
    assert {v["period"] for v in answer["variables"]} == {"2026-11"}


def test_a_variable_is_an_amount_with_a_currency_or_a_quantity(mcp: Mcp) -> None:
    rows = {v["id"]: v for v in mcp.call("list_pay_variables", period="2026-11")["variables"]}
    assert rows["1"] == {
        "id": "1", "person": rows["1"]["person"], "period": "2026-11", "kind": "bonus", "state": "draft",
        "label": "Exceptional bonus", "amount": "1200", "unit": "currency", "currency": "EUR",
    }  # fmt: skip
    assert (rows["3"]["quantity"], rows["3"]["unit"], "amount" not in rows["3"]) == ("18", "units", True)
    assert rows["5"]["quantity"] == "6.5"
    assert rows["1"]["person"]["email"] == "camille.durand@boreal.example"


def test_kinds_of_variables_come_from_the_mapping_and_the_bonus_category(mcp: Mcp) -> None:
    rows = {v["id"]: v["kind"] for v in mcp.call("list_pay_variables", period="2026-11")["variables"]}
    assert rows == {"1": "bonus", "2": "bonus_advance", "3": "allowance", "4": "flat_fee", "5": "overtime"}
    only = mcp.call("list_pay_variables", period="2026-11", kind="bonus_advance")
    assert [v["id"] for v in only["variables"]] == ["2"]


def test_a_state_filter_is_not_supported_because_lucca_has_no_state(mcp: Mcp) -> None:
    assert mcp.error("list_pay_variables", period="2026-11", state="validated").startswith(
        "not_supported: Lucca's variable items have no state"
    )


def test_pay_variables_filter_by_person_in_lucca_and_need_a_period(mcp: Mcp) -> None:
    assert mcp.call("list_pay_variables", period="2026-11", person_id="1")["total"] == 1
    asked = [r for r in mcp.fake.requests if r.url.path.startswith("/remuneration")]
    assert dict(asked[0].url.params)["OwnerIds"] == "1"
    assert mcp.error("list_pay_variables", period="2026-13").startswith("refused: `period`")


def test_the_read_stops_once_a_page_is_older_than_the_month(monkeypatch: pytest.MonkeyPatch) -> None:
    """Newest period first: asked for November, the server need not read October's pages (nor December's twice)."""
    monkeypatch.setattr(client_module, "REMUNERATION_PAGE", 2)
    for mcp in boot():
        assert mcp.call("list_pay_variables", period="2026-12")["total"] == 1
        assert len(mcp.fake.requests) <= 3  # the users, then pages until one ends before 2026-12


def test_every_request_is_a_get_with_the_lucca_key_header(mcp: Mcp) -> None:
    mcp.call("list_absences", **NOVEMBER)
    mcp.call("list_movements")
    mcp.call("list_pay_variables", period="2026-11")
    assert mcp.fake.requests
    assert {r.method for r in mcp.fake.requests} == {"GET"}
    assert {r.headers["authorization"] for r in mcp.fake.requests} == {f"lucca application={KEY}"}


def test_the_answers_are_held_a_few_seconds_so_paging_does_not_read_again() -> None:
    clock = {"now": 0.0}
    for mcp in boot(clock=lambda: clock["now"]):
        mcp.call("list_absences", **NOVEMBER, limit=2)
        before = len(mcp.fake.requests)
        mcp.call("list_absences", **NOVEMBER, limit=2)
        assert len(mcp.fake.requests) == before
        clock["now"] = time.monotonic() + 10_000
        mcp.call("list_absences", **NOVEMBER, limit=2)
        assert len(mcp.fake.requests) > before


def test_the_fake_is_an_httpx_transport_that_refuses_the_wrong_key() -> None:
    fake = FakeLucca()
    request = httpx.Request("GET", "https://boreal.ilucca.net/api/v3/users", headers={"Authorization": "Bearer x"})
    assert fake(request).status_code == 401
