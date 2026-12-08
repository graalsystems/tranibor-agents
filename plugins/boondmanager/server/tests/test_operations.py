# SPDX-License-Identifier: Apache-2.0
"""The behaviour of the reads and the writes on the fake: what they return, what they refuse, what they write."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .conftest import Mcp, World

LINE = {"description": "Consulting, November 2026", "quantity": "18", "unit": "day", "unit_price": "650.00"}


async def test_the_month_end_control_finds_the_timesheets_still_not_validated(mcp: Mcp) -> None:
    found = await mcp.call("list_timesheets", month="2026-11", state="submitted")
    assert [(t["id"], t["person"]["name"], t["days_worked"]) for t in found["timesheets"]] == [
        ("TS-2026-11-002", "Louis Meyer", "20")
    ]
    assert (await mcp.call("list_timesheets", month="2026-10"))["total"] == 0
    sheet = (await mcp.call("get_timesheet", timesheet_id="TS-2026-11-001"))["timesheet"]
    assert len(sheet["lines"]) == 18 and sheet["state"] == "validated"


async def test_the_server_computes_what_remains_on_an_order(mcp: Mcp) -> None:
    with_remaining = await mcp.call("list_orders", with_remaining_only=True)
    assert [(o["id"], o["remaining_amount"], o["remaining_days"]) for o in with_remaining["orders"]] == [
        ("ORD-2026-014", "8125.00", "12.5")
    ]
    order = (await mcp.call("get_order", order_id="ORD-2026-014"))["order"]
    assert order["rates"][0] == {"unit": "day", "unit_price": "650.00"}
    assert "rates" not in with_remaining["orders"][0]


async def test_a_draft_invoice_has_the_servers_totals_and_nothing_is_issued(world: World) -> None:
    answer = await world.mcp.call(
        "create_invoice_draft",
        order_id="ORD-2026-014",
        period="2026-11",
        lines=[LINE, {"description": "Travel", "quantity": "1", "unit": "fixed_price", "unit_price": "120.40"}],
        reference="PO-7781",
        action_key="k1",
    )
    invoice = answer["invoice"]
    assert answer["created"] is True and invoice["state"] == "draft" and "number" not in invoice
    assert (invoice["total_excl_tax"], invoice["tax_amount"], invoice["total_incl_tax"]) == (
        "11820.40",
        "2364.08",
        "14184.48",
    )
    assert [line["amount"] for line in invoice["lines"]] == ["11700.00", "120.40"]
    assert [w["operation"] for w in world.fake.writes] == ["create_invoice_draft"]
    listed = await world.mcp.call("list_invoices", order_id="ORD-2026-014", state="draft")
    assert [i["id"] for i in listed["invoices"]] == [answer["invoice_id"]]


async def test_one_draft_per_order_and_period(scene: Callable[[str], World]) -> None:
    world = scene("draft-exists")
    error = await world.mcp.error(
        "create_invoice_draft", order_id="ORD-2026-014", period="2026-11", lines=[LINE], action_key="k"
    )
    assert error.startswith("conflict: draft_exists") and "INV-D-0041" in error
    assert world.fake.writes == []
    other_month = await world.mcp.call(
        "create_invoice_draft", order_id="ORD-2026-014", period="2026-12", lines=[LINE], action_key="k"
    )
    assert other_month["created"] is True


async def test_a_draft_on_a_closed_order_or_without_lines_is_refused(mcp: Mcp, world: World) -> None:
    closed = await mcp.error("create_invoice_draft", order_id="ORD-2026-003", lines=[LINE], action_key="k")
    assert closed.startswith("conflict: order_closed")
    assert (await mcp.error("create_invoice_draft", order_id="ORD-2026-014", lines=[], action_key="k")).startswith(
        "refused: no_lines"
    )
    assert (await mcp.error("create_invoice_draft", order_id="NOPE", lines=[LINE], action_key="k")).startswith(
        "not_found"
    )
    bad: dict[str, Any] = {**LINE, "quantity": "1.5e3"}
    assert (await mcp.error("create_invoice_draft", order_id="ORD-2026-014", lines=[bad], action_key="k")).startswith(
        "refused"
    )
    assert world.fake.writes == []


async def test_discard_a_draft_but_not_an_issued_invoice(mcp: Mcp, world: World) -> None:
    created = await mcp.call("create_invoice_draft", order_id="ORD-2026-014", lines=[LINE], action_key="a")
    gone = await mcp.call(
        "discard_invoice_draft", invoice_id=created["invoice_id"], reason="Wrong month", action_key="b"
    )
    assert gone == {
        "invoice_id": created["invoice_id"],
        "state": "cancelled",
        "previous_state": "draft",
        "discarded": True,
    }
    again = await mcp.call("discard_invoice_draft", invoice_id=created["invoice_id"], action_key="c")
    assert again["discarded"] is False
    assert (await mcp.error("discard_invoice_draft", invoice_id="INV-2026-0102", action_key="d")).startswith(
        "conflict: not_a_draft"
    )
    assert (await mcp.error("discard_invoice_draft", invoice_id="NOPE", action_key="e")).startswith("not_found")
    assert [w["operation"] for w in world.fake.writes] == ["create_invoice_draft", "discard_invoice_draft"]


async def test_an_expense_decision_changes_the_line_and_a_repeat_changes_nothing(mcp: Mcp, world: World) -> None:
    first = await mcp.call("validate_expense_line", expense_line_id="ER-1:1", comment="Within policy", action_key="v1")
    assert first == {"expense_line_id": "ER-1:1", "state": "validated", "previous_state": "submitted", "changed": True}
    again = await mcp.call("validate_expense_line", expense_line_id="ER-1:1", action_key="v2")
    assert again["changed"] is False and again["state"] == "validated"
    rejected = await mcp.call("reject_expense_line", expense_line_id="ER-2:1", comment="No receipt", action_key="r1")
    assert (rejected["state"], rejected["changed"]) == ("rejected", True)
    assert len(world.fake.writes) == 2  # the repeat wrote nothing


async def test_the_rules_of_an_expense_decision(mcp: Mcp, world: World) -> None:
    assert (await mcp.error("reject_expense_line", expense_line_id="ER-1:1", comment="  ", action_key="k")).startswith(
        "refused: comment_required"
    )
    assert (await mcp.error("validate_expense_line", expense_line_id="ER-4:1", action_key="k")).startswith(
        "conflict: not_submitted"
    )
    assert (await mcp.error("validate_expense_line", expense_line_id="ER-9:9", action_key="k")).startswith("not_found")
    reopened = await mcp.call("reopen_expense_line", expense_line_id="ER-3:1", reason="Check again", action_key="o1")
    assert (reopened["state"], reopened["previous_state"]) == ("submitted", "validated")
    assert world.fake.writes[-1]["operation"] == "decide_expense_line:submitted"


async def test_each_compensation_restores_what_it_undoes(mcp: Mcp) -> None:
    before = (await mcp.call("list_expense_lines", report_id="ER-1"))["expense_lines"][0]["state"]
    done = await mcp.call("validate_expense_line", expense_line_id="ER-1:1", action_key="v")
    undone = await mcp.call(
        "reopen_expense_line", expense_line_id=done["expense_line_id"], reason="Validation undone.", action_key="u"
    )
    assert undone["state"] == before == "submitted"
    created = await mcp.call("create_invoice_draft", order_id="ORD-2026-014", lines=[LINE], action_key="c")
    discarded = await mcp.call(
        "discard_invoice_draft", invoice_id=created["invoice_id"], reason="Creation undone.", action_key="d"
    )
    assert discarded["state"] == "cancelled"
    assert (await mcp.call("get_invoice", invoice_id=created["invoice_id"]))["invoice"]["state"] == "cancelled"
