# SPDX-License-Identifier: Apache-2.0
"""No bank detail, in or out: refused before any tool runs, and absent from every answer."""

from __future__ import annotations

import json

import pytest

from tranibor_boondmanager.errors import Refused
from tranibor_boondmanager.profile import refuse_bank_details

from .conftest import Mcp, World

IBAN = "FR7630006000011234567890189"


@pytest.mark.parametrize(
    "name",
    [
        "iban",
        "bic",
        "swift_code",
        "bank_account",
        "account_number",
        "routing_number",
        "sort_code",
        "bsb",
        "payment_details",
    ],
)
async def test_an_argument_named_like_a_bank_detail_is_refused(name: str, mcp: Mcp, world: World) -> None:
    error = await mcp.error("list_people", **{name: "x"})
    assert error.startswith("refused: ") and "bank detail" in error
    assert world.fake.writes == []


async def test_an_iban_shaped_text_is_refused_wherever_it_sits(mcp: Mcp, world: World) -> None:
    line = {"description": f"Pay to {IBAN}", "quantity": "1", "unit": "day", "unit_price": "1.00"}
    assert "IBAN-shaped" in await mcp.error(
        "create_invoice_draft", order_id="ORD-2026-014", lines=[line], action_key="k"
    )
    assert "IBAN-shaped" in await mcp.error("list_people", name=IBAN)
    assert "IBAN-shaped" in await mcp.error(
        "reject_expense_line", expense_line_id="ER-1:1", comment=IBAN, action_key="k"
    )
    assert world.fake.writes == []


def test_the_platforms_action_key_is_not_read_for_an_iban_shape_but_its_name_is_read() -> None:
    refuse_bank_details({"action_key": IBAN.lower()})  # one key in eighteen looks like one; it is a hash
    with pytest.raises(Refused):
        refuse_bank_details({"note": {"action_key": "x", "bic": "y"}})


async def test_no_answer_of_the_fake_holds_a_bank_detail(mcp: Mcp) -> None:
    text = ""
    for tool, arguments in (
        ("list_people", {}), ("list_projects", {}), ("list_orders", {}), ("list_timesheets", {"month": "2026-11"}),
        ("list_deliveries", {}), ("list_invoices", {}), ("get_invoice", {"invoice_id": "INV-2026-0101"}),
        ("list_absences", {}), ("list_expense_lines", {}), ("get_purchase_settings", {}),
        ("list_card_purchases", {"year": 2026}),
    ):  # fmt: skip
        text += json.dumps(await mcp.call(tool, **arguments))
    for word in ("iban", "bic", "swift", "bank", "account_number", "routing"):
        assert word not in text.lower(), word
