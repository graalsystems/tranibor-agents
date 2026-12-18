# SPDX-License-Identifier: Apache-2.0
"""`expenses/expenses@1` on the fake: the expense types of a person, and lines recorded once each into their report.

What a person's automation (core ADR 0334) relies on: a line is written at most once, whoever proposes it again and
whenever (`[source:<id>]` read back), every line has its own outcome, and nothing reaches the system when the call is
malformed. The fake's December report of P-001 (`ER-5`) is a draft with a line the person typed and one a sync
recorded before (`tx-seed-1`); November's `ER-1` is submitted.
"""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Mcp, World
from .profile_schema import validate_input, validate_output


def line(
    source_id: str, day: str = "2026-12-04", kind: str = "5", amount: str = "18.40", **more: Any
) -> dict[str, Any]:
    return {"source_id": source_id, "date": day, "expense_type_id": kind, "amount": amount, "title": "Toll", **more}


async def record(mcp: Mcp, key: str, person: str, month: str, *lines: dict[str, Any]) -> dict[str, Any]:
    arguments = {"person_id": person, "month": month, "lines": list(lines)}
    validate_input("record_card_expenses", arguments)
    answer = await mcp.call("record_card_expenses", **arguments, action_key=key)
    validate_output("record_card_expenses", answer)
    return answer


def outcomes(answer: dict[str, Any]) -> list[tuple[str, str]]:
    return [(o["source_id"], o["outcome"]) for o in answer["lines"]]


# ─────────────────────────────── list_expense_types ───────────────────────────────


async def test_the_types_in_use_by_name_and_paged(mcp: Mcp) -> None:
    page = await mcp.call("list_expense_types", person_id="P-001")
    validate_output("list_expense_types", page)
    assert [t["name"] for t in page["expense_types"]] == ["Fuel", "Meals", "Parking", "Software", "Tolls", "Travel"]
    assert page["total"] == 6 and page["next_cursor"] is None  # the type no longer in use is not offered
    first = await mcp.call("list_expense_types", person_id="P-001", limit=4)
    rest = await mcp.call("list_expense_types", person_id="P-001", cursor=first["next_cursor"])
    assert [t["id"] for t in first["expense_types"] + rest["expense_types"]] == [t["id"] for t in page["expense_types"]]
    assert {"id": "5", "name": "Tolls", "vat_rate": "20"} in page["expense_types"]


async def test_the_types_of_nobody_are_not_found(mcp: Mcp) -> None:
    assert (await mcp.error("list_expense_types", person_id="P-999")).startswith("not_found: ")
    assert (await mcp.error("list_expense_types")).startswith("1 validation error")


# ─────────────────────────────── record_card_expenses ───────────────────────────────


async def test_a_month_without_a_report_gets_one_and_the_lines(mcp: Mcp, world: World) -> None:
    answer = await record(mcp, "k1", "P-002", "2026-12", line("tx-1"), line("tx-2", kind="1", vat_amount="2.10"))
    assert answer["report_created"] is True and answer["report_state"] == "draft"
    assert outcomes(answer) == [("tx-1", "added"), ("tx-2", "added")]
    assert (answer["added"], answer["already_there"], answer["refused"]) == (2, 0, 0)
    assert [w["operation"] for w in world.fake.writes] == [
        "create_expense_report",
        "append_expense_line",
        "append_expense_line",
    ]
    listed = await mcp.call("list_expense_lines", report_id=answer["report_id"])
    assert [(x["id"], x["category"], x["amount"], x["state"]) for x in listed["expense_lines"]] == [
        (answer["lines"][0]["expense_line_id"], "Tolls", "18.40", "draft"),
        (answer["lines"][1]["expense_line_id"], "Meals", "18.40", "draft"),
    ]
    # The marker comes first, so a title the system shortens loses the person's words, not the marker.
    assert listed["expense_lines"][0]["description"] == "[source:tx-1] Toll"


async def test_the_same_action_replayed_returns_the_first_result_and_writes_nothing(mcp: Mcp, world: World) -> None:
    first = await record(mcp, "same", "P-002", "2026-12", line("tx-1"))
    writes = len(world.fake.writes)
    assert await record(mcp, "same", "P-002", "2026-12", line("tx-1")) == first
    assert len(world.fake.writes) == writes
    other = await mcp.error(
        "record_card_expenses", person_id="P-002", month="2026-12", lines=[line("tx-9")], action_key="same"
    )
    assert other.startswith("conflict: action_key_reused")


async def test_a_line_proposed_again_by_another_action_is_already_there(mcp: Mcp, world: World) -> None:
    """Next week's batch, or a replay after a restart: the key is new, the marker in the report answers."""
    first = await record(mcp, "week-1", "P-002", "2026-12", line("tx-1"))
    writes = len(world.fake.writes)
    again = await record(mcp, "week-2", "P-002", "2026-12", line("tx-1"), line("tx-3"))
    assert outcomes(again) == [("tx-1", "already_there"), ("tx-3", "added")]
    assert again["lines"][0]["expense_line_id"] == first["lines"][0]["expense_line_id"]
    assert again["report_id"] == first["report_id"] and again["report_created"] is False
    assert [w["operation"] for w in world.fake.writes[writes:]] == ["append_expense_line"]


async def test_a_draft_report_keeps_its_lines_and_gets_the_new_ones(mcp: Mcp, world: World) -> None:
    answer = await record(mcp, "k", "P-001", "2026-12", line("tx-seed-1", kind="6"), line("tx-7"))
    assert answer["report_id"] == "ER-5" and answer["report_created"] is False
    assert outcomes(answer) == [("tx-seed-1", "already_there"), ("tx-7", "added")]
    assert answer["lines"][0]["expense_line_id"] == "ER-5:2"
    listed = await mcp.call("list_expense_lines", report_id="ER-5")
    assert [x["description"] for x in listed["expense_lines"]] == [
        "Taxi",
        "[source:tx-seed-1] Parking, station",
        "[source:tx-7] Toll",
    ]


async def test_each_line_has_its_outcome_and_a_refused_one_stops_no_other(mcp: Mcp) -> None:
    answer = await record(
        mcp,
        "k",
        "P-002",
        "2026-12",
        line("tx-1", kind="7"),  # no longer in use
        line("tx-2", kind="99"),
        line("tx-3", day="2026-11-30"),
        line("tx-4"),
    )
    assert outcomes(answer) == [("tx-1", "refused"), ("tx-2", "refused"), ("tx-3", "refused"), ("tx-4", "added")]
    reasons = [o.get("reason", "") for o in answer["lines"]]
    assert reasons[0].startswith("unknown_expense_type: ") and reasons[1].startswith("unknown_expense_type: ")
    assert reasons[2].startswith("date_outside_month: ") and "expense_line_id" not in answer["lines"][0]
    assert (answer["added"], answer["refused"]) == (1, 3)


async def test_a_submitted_report_is_not_changed_behind_its_person(mcp: Mcp, world: World) -> None:
    answer = await record(mcp, "k", "P-001", "2026-11", line("tx-1", day="2026-11-04"))
    assert answer["report_id"] == "ER-1" and answer["report_state"] == "submitted"
    assert outcomes(answer) == [("tx-1", "refused")] and answer["lines"][0]["reason"].startswith("report_submitted: ")
    assert world.fake.writes == []


async def test_no_report_is_created_empty(mcp: Mcp, world: World) -> None:
    answer = await record(mcp, "k", "P-002", "2027-01", line("tx-1", day="2027-01-04", kind="99"))
    assert answer["report_id"] is None and answer["report_state"] is None and answer["refused"] == 1
    assert world.fake.writes == []


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ([], "refused: no_lines"),
        ([line("tx-1"), line("tx-1")], "refused: duplicate_source_id"),
        ([line("tx 1")], "refused: line 1 source_id"),
        ([line("tx-1", amount="18,40")], "refused: line 1 amount"),
        ([line("tx-1", amount="0")], "refused: line 1 amount must be greater than zero"),
        ([line("tx-1", vat_amount="20.00")], "refused: line 1 vat_amount is more than its amount"),
        ([line("tx-1", day="04/12/2026")], "refused: line 1 date"),
        ([line("tx-1", currency="JPY")], "refused: line 1 currency"),
        ([line("tx-1", receipt="x")], "refused: line 1: unknown field 'receipt'"),
        ([{**line("tx-1"), "title": "x" * 201}], "refused: line 1 title is longer than 200"),
        ([line(f"tx-{n}") for n in range(101)], "refused: lines holds at most 100"),
    ],
)
async def test_a_malformed_call_writes_nothing(
    mcp: Mcp, world: World, lines: list[dict[str, Any]], expected: str
) -> None:
    error = await mcp.error("record_card_expenses", person_id="P-002", month="2026-12", lines=lines, action_key="k")
    assert error.startswith(expected), error
    assert world.fake.writes == []


async def test_without_a_key_or_a_person_nothing_is_written(mcp: Mcp, world: World) -> None:
    arguments = {"person_id": "P-002", "month": "2026-12", "lines": [line("tx-1")]}
    assert (await mcp.error("record_card_expenses", **arguments)).startswith("refused: record_card_expenses needs")
    assert (await mcp.error("record_card_expenses", **{**arguments, "person_id": "P-999"}, action_key="k")).startswith(
        "not_found: "
    )
    assert (await mcp.error("record_card_expenses", **{**arguments, "month": "2026-13"}, action_key="k")).startswith(
        "refused: month"
    )
    assert world.fake.writes == []


async def test_a_bank_detail_in_a_title_is_refused_before_anything(mcp: Mcp, world: World) -> None:
    error = await mcp.error(
        "record_card_expenses",
        person_id="P-002",
        month="2026-12",
        lines=[line("tx-1", title="Refund to FR76 3000 6000 0112 3456 7890 189")],
        action_key="k",
    )
    assert error.startswith("refused: ") and "IBAN" in error
    assert world.fake.writes == []
