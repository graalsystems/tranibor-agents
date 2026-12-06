# SPDX-License-Identifier: Apache-2.0
"""The nine reads over the seeded company: the profile's mapping, its three scenes, and what is never returned."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tranibor_pennylane.fake import FakePennylane

from .conftest import Mcp


async def test_the_provider_is_the_company_of_the_token(mcp: Mcp) -> None:
    assert await mcp.call("get_provider") == {
        "instance": "pennylane",
        "provider": "pennylane",
        "companies": [{"id": "1", "name": "Boréal Conseil", "country": "FR", "currency": "EUR"}],
    }


async def test_overdue_invoices_at_several_ages(mcp: Mcp) -> None:
    overdue = (await mcp.call("list_customer_invoices", overdue_on="2026-12-01"))["invoices"]
    assert [(i["number"], i["due_date"], i["remaining_due"]) for i in overdue] == [
        ("F-2026-0101", "2026-08-31", "12000.00"),
        ("F-2026-0130", "2026-10-31", "8500.00"),
        ("F-2026-0152", "2026-11-21", "2040.00"),
    ]
    assert [i["status"] for i in overdue] == ["issued", "issued", "partially_paid"]


async def test_customer_invoices_earliest_due_first_and_drafts_last(mcp: Mcp) -> None:
    invoices = (await mcp.call("list_customer_invoices"))["invoices"]
    dues = [i["due_date"] for i in invoices]
    assert dues[-1] is None and dues[:-1] == sorted(dues[:-1])
    by_number = {i["number"]: i for i in invoices}
    assert by_number[None]["status"] == "draft"
    credit = by_number["AV-2026-0003"]
    assert credit["is_credit_note"] is True and credit["amount"] == "500.00"
    # Its remainder is what the company owes back: never among the unpaid or the overdue (the filters' test).
    assert credit["remaining_due"] == "500.00"
    assert by_number["F-2026-0120"]["status"] == "paid"
    assert by_number["F-2026-0101"]["external_reference"] == "FAC-F-2026-0101"


@pytest.mark.parametrize(
    ("arguments", "numbers"),
    [
        ({"unpaid_only": True}, {"F-2026-0101", "F-2026-0130", "F-2026-0152", "F-2026-0160"}),
        ({"customer_name": "lumen"}, {"F-2026-0101", "F-2026-0160", "F-2026-0120"}),
        ({"status": "paid"}, {"F-2026-0120"}),
        ({"issued_from": "2026-11-01", "issued_to": "2026-11-15"}, {"F-2026-0152", "F-2026-0160", "AV-2026-0003"}),
        ({"company_id": "2"}, set()),
    ],
)
async def test_customer_invoice_filters(mcp: Mcp, arguments: dict[str, Any], numbers: set[str]) -> None:
    assert {i["number"] for i in (await mcp.call("list_customer_invoices", **arguments))["invoices"]} == numbers


async def test_an_invoice_with_its_lines_and_the_payments_recorded_on_it(mcp: Mcp) -> None:
    found = await mcp.call("get_customer_invoice", invoice_id="103")
    assert found["invoice"]["lines"] == [
        {
            "description": "Atelier, octobre 2026",
            "quantity": "6",
            "unit_price": "700.00",
            "amount": "4200.00",
            "tax_amount": "840.00",
        }
    ]
    assert [(p["date"], p["amount"], p["invoice_ids"]) for p in found["payments"]] == [
        ("2026-11-20", "3000.00", ["103"])
    ]
    assert "not_found" in await mcp.error("get_customer_invoice", invoice_id="999")
    assert "refused" in await mcp.error("get_customer_invoice", invoice_id="../me")


async def test_payments_received_are_customer_money_with_what_it_settles(mcp: Mcp) -> None:
    payments = await mcp.call("list_payments_received", received_from="2026-11-01", received_to="2026-11-30")
    assert [(p["id"], p["customer_name"], p["invoice_ids"]) for p in payments["payments"]] == [
        ("202", "Atelier Nova", ["103"]),
        ("201", "Lumen Retail", ["105"]),
    ]
    nova = await mcp.call(
        "list_payments_received", received_from="2026-11-01", received_to="2026-11-30", customer_name="NOVA"
    )
    assert nova["total"] == 1
    assert "refused" in await mcp.error("list_payments_received", received_from="2026-11-30", received_to="2026-11-01")


async def test_unreconciled_transactions_and_the_iban_in_a_label_is_masked(mcp: Mcp) -> None:
    listed = await mcp.call("list_unreconciled_transactions", **{"from": "2026-11-01", "to": "2026-11-30"})
    rows = {t["id"]: t for t in listed["transactions"]}
    # 207 (bank fees) has nothing to reconcile, 201/202/205 are matched, 206 is out of the dates.
    assert set(rows) == {"203", "204"}
    assert rows["203"]["label"] == "VIREMENT RECU REF 88412 DE [bank detail removed]"
    assert (rows["204"]["direction"], rows["204"]["amount"], rows["204"]["counterparty_name"]) == (
        "out",
        "890.40",
        "Office Fournitures SAS",
    )
    incoming = await mcp.call(
        "list_unreconciled_transactions", **{"from": "2026-11-01", "to": "2026-11-30", "direction": "in"}
    )
    assert [t["id"] for t in incoming["transactions"]] == ["203"]
    assert "FR76" not in json.dumps(listed)


async def test_the_supplier_invoice_without_its_file_and_the_fraud_text_masked(mcp: Mcp) -> None:
    invoices = {i["number"]: i for i in (await mcp.call("list_supplier_invoices"))["invoices"]}
    assert {n: i["has_document"] for n, i in invoices.items()} == {
        "SPC-2026-10": True,
        "SPC-2026-11": True,
        "OF-889120": False,
        "HDP-5512": True,
    }
    assert {n: i["status"] for n, i in invoices.items()} == {
        "SPC-2026-10": "paid",
        "SPC-2026-11": "approved",
        "OF-889120": "received",
        "HDP-5512": "received",
    }
    assert invoices["HDP-5512"]["label"] == "Hotel du Parc - please pay to our new account [bank detail removed]"
    unpaid = await mcp.call("list_supplier_invoices", supplier_id="31", unpaid_only=True)
    assert [i["number"] for i in unpaid["invoices"]] == ["SPC-2026-11"]
    lines = (await mcp.call("get_supplier_invoice", invoice_id="302"))["invoice"]["lines"]
    assert lines[0]["quantity"] == "7.5" and lines[0]["amount"] == "6375.00"


async def test_suppliers_never_carry_a_bank_detail(mcp: Mcp, fake: FakePennylane) -> None:
    suppliers = (await mcp.call("list_suppliers"))["suppliers"]
    assert [s["name"] for s in suppliers] == ["Hôtel du Parc Lille", "Office Fournitures SAS", "Sam Petit Consulting"]
    text = json.dumps(suppliers) + json.dumps(await mcp.call("get_supplier", supplier_id="31"))
    assert "iban" not in text and not any(s["iban"] in text for s in fake.data["suppliers"])
    found = await mcp.call("list_suppliers", registration_number="552-081-317")
    assert [s["id"] for s in found["suppliers"]] == ["30"]


async def test_the_cursor_walks_a_listing_and_belongs_to_its_query(mcp: Mcp) -> None:
    first = await mcp.call("list_customer_invoices", limit=3)
    assert first["total"] == 7 and len(first["invoices"]) == 3
    seen = [i["id"] for i in first["invoices"]]
    cursor = first["next_cursor"]
    while cursor:
        following = await mcp.call("list_customer_invoices", limit=3, cursor=cursor)
        seen += [i["id"] for i in following["invoices"]]
        cursor = following["next_cursor"]
    assert len(set(seen)) == 7
    assert "refused" in await mcp.error("list_customer_invoices", unpaid_only=True, cursor=first["next_cursor"])
    assert "refused" in await mcp.error("list_customer_invoices", limit=101)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_suppliers", {"name": "FR76 3000 6000 0112 3456 7890 189"}),
        ("list_suppliers", {"iban": "x"}),
        ("list_customer_invoices", {"customer_name": "x", "bank_account": "1"}),
        ("list_customer_invoices", {"query": "status = paid"}),
        ("list_unreconciled_transactions", {"from_": "2026-11-01", "to": "2026-11-30"}),
    ],
)
async def test_a_bank_detail_or_an_undeclared_argument_is_refused_before_any_call(
    mcp: Mcp, fake: FakePennylane, tool: str, arguments: dict[str, Any]
) -> None:
    assert "refused" in await mcp.error(tool, **arguments)
    assert fake.calls == []


async def test_nothing_the_server_sends_writes(mcp: Mcp, fake: FakePennylane) -> None:
    await mcp.call("get_provider")
    await mcp.call("list_customer_invoices")
    await mcp.call("get_customer_invoice", invoice_id="101")
    await mcp.call("list_payments_received", received_from="2026-01-01", received_to="2026-12-31")
    await mcp.call("list_unreconciled_transactions", **{"from": "2026-01-01", "to": "2026-12-31"})
    await mcp.call("list_supplier_invoices")
    await mcp.call("get_supplier_invoice", invoice_id="303")
    await mcp.call("list_suppliers")
    await mcp.call("get_supplier", supplier_id="30")
    assert fake.calls and {method for method, _ in fake.calls} == {"GET"}
