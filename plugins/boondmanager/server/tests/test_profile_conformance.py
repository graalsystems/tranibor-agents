# SPDX-License-Identifier: Apache-2.0
"""The server on its fake answers every tool of the profile in the shape the profile says, errors included."""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Mcp, World
from .profile_schema import served_tools, validate_input, validate_output

KEY = {"action_key": "key-conformance-1"}

#: One valid call for each tool of the profile, on the default scene.
CALLS: dict[str, dict[str, Any]] = {
    "get_provider": {},
    "list_people": {"kind": "employee"},
    "get_person": {"person_id": "P-001"},
    "list_projects": {"client_id": "C-01"},
    "get_project": {"project_id": "PR-101"},
    "list_orders": {"with_remaining_only": True},
    "get_order": {"order_id": "ORD-2026-014"},
    "list_timesheets": {"month": "2026-11"},
    "get_timesheet": {"timesheet_id": "TS-2026-11-001"},
    "list_deliveries": {"order_id": "ORD-2026-014"},
    "list_invoices": {"period": "2026-10"},
    "get_invoice": {"invoice_id": "INV-2026-0101"},
    "list_absences": {"from": "2026-11-01", "to": "2026-12-31"},
    "list_expense_lines": {"from": "2026-10-01", "state": "submitted"},
    "list_leave_balances": {"kind": "paid_leave", "as_of": "2026-11-30"},  # always not_supported: see below
    "list_movements": {"from": "2026-01-01"},
    "list_pay_variables": {"period": "2026-11"},
    "list_expense_types": {"person_id": "P-001"},
    "create_invoice_draft": {
        "order_id": "ORD-2026-014",
        "period": "2026-11",
        "lines": [
            {
                "description": "Consulting, November 2026",
                "quantity": "18",
                "unit": "day",
                "unit_price": "650.00",
                "timesheet_id": "TS-2026-11-001",
            }
        ],
        **KEY,
    },
    "discard_invoice_draft": {"invoice_id": "INV-2026-0101", "reason": "x", **KEY},  # replaced below
    "validate_expense_line": {"expense_line_id": "ER-1:1", "comment": "ok", **KEY},
    "reject_expense_line": {"expense_line_id": "ER-2:1", "comment": "No receipt", **KEY},
    "reopen_expense_line": {"expense_line_id": "ER-3:1", "reason": "Look again", **KEY},
    "list_companies": {"name": "nord"},
    "get_company": {"company_id": "C-03"},
    "list_contacts": {"company_id": "C-01"},
    "get_contact": {"contact_id": "K-01"},
    "list_opportunities": {"outcome": "open"},
    "get_opportunity": {"opportunity_id": "O-04"},
    "list_activities": {"company_id": "C-01"},
    "list_activity_types": {"about": "contact"},
    "log_activity": {"about": "contact", "about_id": "K-03", "type_id": "63", "text": "Report of the meeting.", **KEY},
    "delete_activity": {"activity_id": "A-201", **KEY},  # replaced below
    "record_card_expenses": {
        "person_id": "P-002",
        "month": "2026-12",
        "lines": [
            {
                "source_id": "tx-501",
                "date": "2026-12-04",
                "expense_type_id": "5",
                "amount": "18.40",
                "vat_amount": "3.07",
                "title": "Motorway toll",
            }
        ],
        **KEY,
    },
    "get_purchase_settings": {},
    "list_card_purchases": {"year": 2026, "month": "2026-12"},
    "open_card_purchase": {"title": "CB BOR AM 2027", "year": 2027, "model_purchase_id": "401", **KEY},
    "record_card_month": {
        "purchase_id": "401",
        "month": "2026-12",
        "lines": [
            {
                "source_id": "tx-601",
                "date": "2026-12-04",
                "label": "CB MOTORWAY TOLL",
                "category": "Travel",
                "amount_excl_tax": "15.33",
                "vat_amount": "3.07",
                "amount_incl_tax": "18.40",
                "receipt": True,
            }
        ],
        **KEY,
    },
}


def test_there_is_a_call_for_every_tool_of_the_profile() -> None:
    assert set(CALLS) == set(served_tools())


@pytest.mark.parametrize("tool", sorted(set(CALLS) - {"list_leave_balances"}))
async def test_every_tool_answers_in_the_profiles_shape(tool: str, world: World) -> None:
    arguments = dict(CALLS[tool])
    if tool == "discard_invoice_draft":
        created = await world.mcp.call("create_invoice_draft", **CALLS["create_invoice_draft"], **{})
        arguments["invoice_id"] = created["invoice_id"]
        arguments["action_key"] = "key-conformance-2"
    if tool == "delete_activity":
        logged = await world.mcp.call("log_activity", **CALLS["log_activity"])
        arguments["activity_id"] = logged["activity_id"]
        arguments["action_key"] = "key-conformance-3"
    validate_input(tool, {k: v for k, v in arguments.items() if k != "action_key"})
    answer = await world.mcp.call(tool, **arguments)
    validate_output(tool, answer)


async def test_the_one_tool_that_cannot_answer_says_so_in_the_profiles_error(mcp: Mcp) -> None:
    validate_input("list_leave_balances", CALLS["list_leave_balances"])
    assert (await mcp.error("list_leave_balances", **CALLS["list_leave_balances"])).startswith("not_supported: ")


async def test_a_listing_is_paged_by_a_cursor_that_only_the_server_reads(mcp: Mcp) -> None:
    seen: list[str] = []
    page = await mcp.call("list_expense_lines", limit=2)
    assert page["total"] == 7 and len(page["expense_lines"]) == 2 and page["next_cursor"]
    while True:
        seen += [line["id"] for line in page["expense_lines"]]
        if page["next_cursor"] is None:
            break
        page = await mcp.call("list_expense_lines", limit=2, cursor=page["next_cursor"])
    assert len(seen) == len(set(seen)) == 7
    assert (await mcp.error("list_expense_lines", cursor="not-a-cursor")).startswith("refused: bad_cursor")


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("get_person", {"person_id": "P-999"}, "not_found: "),
        ("get_invoice", {"invoice_id": "nope"}, "not_found: "),
        ("list_timesheets", {}, "1 validation error for list_timesheetsArguments"),
        ("list_timesheets", {"month": "2026-13"}, "refused: month must be a month YYYY-MM"),
        ("list_people", {"limit": 101}, "refused: limit must be between 1 and 100"),
        ("list_people", {"status": "gone"}, "refused: status must be one of"),
        ("list_absences", {"from": "11/2026"}, "refused: from must be a date YYYY-MM-DD"),
        ("list_people", {"surprise": 1}, "refused: list_people takes no argument surprise"),
    ],
)
async def test_the_typed_errors_of_the_profile(tool: str, arguments: dict[str, Any], expected: str, mcp: Mcp) -> None:
    assert (await mcp.error(tool, **arguments)).startswith(expected)
