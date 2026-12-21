# SPDX-License-Identifier: Apache-2.0
"""The platform's `action_key`: the same governed action writes once; another call under it is a conflict."""

from __future__ import annotations

from typing import Any

from .conftest import Mcp, World

LINE = {"description": "Consulting", "quantity": "2", "unit": "day", "unit_price": "650.00"}
CARD_LINE = {
    "source_id": "tx-601",
    "date": "2026-12-04",
    "label": "CB MOTORWAY TOLL",
    "category": "Travel",
    "amount_excl_tax": "15.33",
    "vat_amount": "3.07",
    "amount_incl_tax": "18.40",
    "receipt": True,
}


async def test_a_write_without_a_key_is_refused_and_writes_nothing(mcp: Mcp, world: World) -> None:
    for tool, arguments in (
        ("create_invoice_draft", {"order_id": "ORD-2026-014", "lines": [LINE]}),
        ("discard_invoice_draft", {"invoice_id": "INV-D-1"}),
        ("validate_expense_line", {"expense_line_id": "ER-1:1"}),
        ("reject_expense_line", {"expense_line_id": "ER-1:1", "comment": "no"}),
        ("reopen_expense_line", {"expense_line_id": "ER-3:1"}),
        ("open_card_purchase", {"title": "CB BOR AM 2027", "year": 2027, "model_purchase_id": "401"}),
        ("record_card_month", {"purchase_id": "401", "month": "2026-12", "lines": [CARD_LINE]}),
    ):
        assert (await mcp.error(tool, **arguments)).startswith("refused: "), tool
    assert world.fake.writes == []
    assert world.runtime.fake_purchases is not None and world.runtime.fake_purchases.writes == []


async def test_the_same_key_and_call_returns_the_first_result_with_created_false(mcp: Mcp, world: World) -> None:
    arguments = {"order_id": "ORD-2026-014", "period": "2026-11", "lines": [LINE], "action_key": "same"}
    first = await mcp.call("create_invoice_draft", **arguments)
    replay = await mcp.call("create_invoice_draft", **arguments)
    assert first["created"] is True and replay["created"] is False
    assert replay["invoice_id"] == first["invoice_id"] and replay["invoice"] == first["invoice"]
    assert len(world.fake.writes) == 1


async def test_the_same_key_with_another_call_is_a_conflict(mcp: Mcp, world: World) -> None:
    await mcp.call("validate_expense_line", expense_line_id="ER-1:1", action_key="k")
    other = await mcp.error("reject_expense_line", expense_line_id="ER-2:1", comment="no", action_key="k")
    assert other.startswith("conflict: action_key_reused")
    assert len(world.fake.writes) == 1


async def test_a_failed_write_is_not_remembered(mcp: Mcp, world: World) -> None:
    assert (await mcp.error("validate_expense_line", expense_line_id="ER-4:1", action_key="k")).startswith("conflict")
    ok = await mcp.call("validate_expense_line", expense_line_id="ER-1:1", action_key="k")
    assert ok["changed"] is True


async def test_a_replay_after_a_restart_finds_the_draft_the_first_attempt_wrote(world: World) -> None:
    """A new process has no memory of the key; the system does (`Writer.draft_of_action`)."""
    from tranibor_boondmanager.tools import TimeBillingTools

    arguments: dict[str, Any] = {
        "order_id": "ORD-2026-014",
        "period": "2026-11",
        "lines": [LINE],
        "action_key": "restart",
    }
    first = await world.mcp.call("create_invoice_draft", **arguments)
    restarted = TimeBillingTools(world.fake)
    replay = await restarted.create_invoice_draft(**arguments)
    assert replay["invoice_id"] == first["invoice_id"] and replay["created"] is False
    assert len(world.fake.writes) == 1


async def test_a_month_recorded_before_a_restart_is_already_there_after_it(world: World) -> None:
    """The month's payment holds the action's marker: a new process finds it there (`PaymentRecord.marker`)."""
    from tranibor_boondmanager.tools import TimeBillingTools

    purchases = world.runtime.fake_purchases
    assert purchases is not None
    arguments: dict[str, Any] = {"purchase_id": "401", "month": "2026-12", "lines": [CARD_LINE], "action_key": "r"}
    first = await world.mcp.call("record_card_month", **arguments)
    restarted = TimeBillingTools(world.fake, None, purchases)
    replay = await restarted.record_card_month(**arguments)
    assert first["outcome"] == "recorded" and replay["outcome"] == "already_there"
    assert replay["payment_id"] == first["payment_id"]
    assert len(purchases.writes) == 2  # the payment and its document, once
