# SPDX-License-Identifier: Apache-2.0
"""The three writes: keyed by the platform's `action_key`, refused without one, replayed with it, and stopped by the
records' state (PROFILE.md, "Rules" and "Writes")."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_boondmanager.app import Runtime, build_server
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.fake import FakeBoond

from .conftest import Mcp

LINES = [{"description": "Consulting, November 2026", "quantity": "10", "unit_price": "850.00", "delivery_id": "50"}]


def writes(fake: FakeBoond) -> list[tuple[str, str]]:
    return [call for call in fake.calls if call[0] != "GET"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("create_invoice_draft", {"order_id": "40", "lines": LINES}),
        ("delete_invoice_draft", {"invoice_id": "72", "reason": "Duplicate."}),
        ("validate_expense_report", {"report_id": "90"}),
    ],
)
async def test_every_write_refuses_a_call_without_its_action_key(
    mcp: Mcp, fake: FakeBoond, tool: str, arguments: dict[str, Any]
) -> None:
    assert "refused" in await mcp.error(tool, **arguments)
    assert "refused" in await mcp.error(tool, **arguments, action_key="")
    assert writes(fake) == []


async def test_a_draft_is_created_with_the_servers_totals_and_lowers_what_remains(mcp: Mcp, fake: FakeBoond) -> None:
    created = await mcp.call("create_invoice_draft", order_id="40", lines=LINES, period="2026-11", action_key="a-1")
    assert created["created"] is True and created["state"] == "draft"
    invoice = created["invoice"]
    assert (invoice["amount"], invoice["period"], invoice["order_id"]) == ("8500.00", "2026-11", "40")
    assert invoice["lines"][0]["description"] == "Consulting, November 2026"
    assert writes(fake) == [("POST", "/invoices")]
    sent = fake.data["invoices"][-1]["attributes"]["invoiceRecords"][0]
    assert sent["taxRates"] == [1] and sent["invoiceRecordType"] is None
    assert (await mcp.call("get_order", order_id="40"))["order"]["remaining"] == "51500.00"


async def test_the_same_key_and_call_answer_the_first_result_and_write_nothing(mcp: Mcp, fake: FakeBoond) -> None:
    first = await mcp.call("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    again = await mcp.call("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    assert again == first and writes(fake) == [("POST", "/invoices")]
    other = await mcp.error("create_invoice_draft", order_id="41", lines=LINES, action_key="a-1")
    assert other.endswith("conflict: this `action_key` was already used for another call")


async def test_a_restart_finds_the_draft_the_call_already_created() -> None:
    settings = Settings.from_env({"BOONDMANAGER_FAKE": "1"})
    before, after = Runtime(settings), Runtime(settings)
    after.fake = before.fake
    assert before.fake is not None
    after.client = before.client
    after.tools.client = before.client
    first = await Mcp(build_server(before)).call("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    replay = await Mcp(build_server(after)).call("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    assert replay["invoice_id"] == first["invoice_id"] and replay["created"] is False
    assert [c for c in before.fake.calls if c[0] == "POST"] == [("POST", "/invoices")]


async def test_a_human_draft_of_the_same_amount_is_not_taken_for_this_one(mcp: Mcp) -> None:
    # Draft 72 exists on order 40 for November at 12 750.00, made by a person, without these lines.
    same_amount = [{"description": "Consulting", "quantity": "15", "unit_price": "850.00"}]
    created = await mcp.call(
        "create_invoice_draft", order_id="40", lines=same_amount, period="2026-11", action_key="a-1"
    )
    assert created["created"] is True and created["invoice_id"] != "72"


@pytest.mark.parametrize(
    ("order_id", "lines", "expected"),
    [
        # The scene: 1 000.00 remains on order 41.
        ("41", [{"description": "Consulting", "quantity": "2", "unit_price": "780.00"}], "conflict: the draft"),
        ("42", [{"description": "Consulting", "quantity": "1", "unit_price": "1.00"}], "conflict: order 42 is closed"),
        ("999", LINES, "not_found"),
        ("41", LINES, "not_found: delivery 50 is not on order 41"),
        ("40", [{"description": "x", "quantity": "1", "unit_price": "1.234"}], "refused"),
        ("40", [{"description": "x", "quantity": "1", "unit_price": "-5"}], "refused"),
        ("40", [{"description": "", "quantity": "1", "unit_price": "5"}], "refused"),
        ("40", [{"description": "x", "quantity": "1", "unit_price": "5", "vat": "20"}], "refused"),
        ("40", [], "refused"),
    ],
)
async def test_a_draft_the_records_do_not_allow_writes_nothing(
    mcp: Mcp, fake: FakeBoond, order_id: str, lines: list[dict[str, str]], expected: str
) -> None:
    assert expected in await mcp.error("create_invoice_draft", order_id=order_id, lines=lines, action_key="a-1")
    assert writes(fake) == []


async def test_a_failed_write_is_not_remembered(mcp: Mcp) -> None:
    too_much = [{"description": "Consulting", "quantity": "2", "unit_price": "780.00"}]
    assert "conflict" in await mcp.error("create_invoice_draft", order_id="41", lines=too_much, action_key="a-1")
    fitting = [{"description": "Consulting", "quantity": "1", "unit_price": "780.00"}]
    assert (await mcp.call("create_invoice_draft", order_id="41", lines=fitting, action_key="a-1"))["created"]


async def test_without_a_tax_rate_a_draft_is_not_supported_and_reads_still_work() -> None:
    runtime = Runtime(Settings.from_env({"BOONDMANAGER_FAKE": "1"}))
    runtime.tools.settings = runtime.settings.model_copy(update={"tax_rate_id": None})
    mcp = Mcp(build_server(runtime))
    assert "not_supported" in await mcp.error("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    assert (await mcp.call("get_order", order_id="40"))["order"]["remaining"] == "60000.00"


async def test_only_a_draft_is_deleted_and_a_deleted_one_answers_false(mcp: Mcp, fake: FakeBoond) -> None:
    issued = await mcp.error("delete_invoice_draft", invoice_id="70", reason="Wrong.", action_key="d-1")
    assert "conflict" in issued and writes(fake) == []
    assert await mcp.call("delete_invoice_draft", invoice_id="72", reason="Duplicate.", action_key="d-2") == {
        "invoice_id": "72",
        "deleted": True,
    }
    again = await mcp.call("delete_invoice_draft", invoice_id="72", reason="Duplicate.", action_key="d-3")
    assert again == {"invoice_id": "72", "deleted": False}
    assert writes(fake) == [("DELETE", "/invoices/72")]
    assert "refused" in await mcp.error("delete_invoice_draft", invoice_id="72", reason=" ", action_key="d-4")


async def test_the_compensation_deletes_the_draft_it_created(mcp: Mcp) -> None:
    created = await mcp.call("create_invoice_draft", order_id="40", lines=LINES, action_key="a-1")
    undone = await mcp.call(
        "delete_invoice_draft", invoice_id=created["invoice_id"], reason="Creation undone.", action_key="a-1/undo"
    )
    assert undone["deleted"] is True
    assert (await mcp.call("get_order", order_id="40"))["order"]["remaining"] == "60000.00"


async def test_a_submitted_report_is_validated_once(mcp: Mcp, fake: FakeBoond) -> None:
    first = await mcp.call("validate_expense_report", report_id="90", action_key="v-1")
    assert first == {"report_id": "90", "state": "validated", "previous_state": "submitted", "validated": True}
    assert await mcp.call("validate_expense_report", report_id="90", action_key="v-1") == first
    assert "conflict" in await mcp.error("validate_expense_report", report_id="90", action_key="v-2")
    assert "conflict" in await mcp.error("validate_expense_report", report_id="95", action_key="v-3")
    assert writes(fake) == [("POST", "/expenses-reports/90/validate")]
