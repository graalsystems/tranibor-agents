# SPDX-License-Identifier: Apache-2.0
"""The nine tools on the fake company (Boreal Conseil, 2026-07-15): what each answers, filter by filter."""

from __future__ import annotations

import pytest

from .conftest import Mcp


def numbers(page: dict[str, object], key: str = "invoices") -> list[str | None]:
    return [i.get("number") for i in page[key]]  # type: ignore[attr-defined]


def test_get_provider_names_the_instance_the_system_and_the_company(mcp: Mcp) -> None:
    assert mcp.call("get_provider") == {
        "instance": "pennylane-boreal",
        "provider": "Pennylane",
        "entity": "Boreal Conseil",
    }


def test_customer_invoices_come_by_issue_date_then_id_without_drafts(mcp: Mcp) -> None:
    page = mcp.call("list_customer_invoices")
    assert numbers(page) == ["FAC-2026-0001", "FAC-2026-0002", "FAC-2026-0003", "AV-2026-0001", "FAC-2026-0004",
                             "FAC-2026-0005", "FAC-2026-0008"]  # fmt: skip
    assert page["total"] == 7 and page["next_cursor"] is None


def test_a_draft_is_listed_only_when_the_state_asks_and_has_no_number(mcp: Mcp) -> None:
    page = mcp.call("list_customer_invoices", state="draft")
    assert [i["state"] for i in page["invoices"]] == ["draft"] and "number" not in page["invoices"][0]
    assert page["invoices"][0]["amount_remaining"] == "1440.00"  # a draft owes all of it, nothing is paid


def test_amounts_are_text_and_paid_is_total_minus_remaining(mcp: Mcp) -> None:
    partly = mcp.call("list_customer_invoices", payment_status="partially_paid")["invoices"]
    assert [(i["number"], i["total_incl_tax"], i["amount_paid"], i["amount_remaining"]) for i in partly] == [
        ("FAC-2026-0003", "6000.00", "4000.00", "2000.00")
    ]


@pytest.mark.parametrize(
    ("status", "numbers_"),
    [
        ("paid", ["FAC-2026-0001", "FAC-2026-0008"]),
        ("unpaid", ["FAC-2026-0002", "AV-2026-0001", "FAC-2026-0004", "FAC-2026-0005"]),
    ],
)
def test_the_payment_status_filter(mcp: Mcp, status: str, numbers_: list[str]) -> None:
    assert numbers(mcp.call("list_customer_invoices", payment_status=status)) == numbers_


def test_overdue_on_keeps_the_unpaid_ones_due_before_that_day(mcp: Mcp) -> None:
    page = mcp.call("list_customer_invoices", overdue_on="2026-07-15")
    assert numbers(page) == ["FAC-2026-0002", "FAC-2026-0003", "AV-2026-0001"]
    assert numbers(mcp.call("list_customer_invoices", overdue_on="2026-06-20")) == ["FAC-2026-0002", "AV-2026-0001"]


def test_due_before_is_strict(mcp: Mcp) -> None:
    assert numbers(mcp.call("list_customer_invoices", due_before="2026-07-30")) == [
        "FAC-2026-0001", "FAC-2026-0002", "FAC-2026-0003", "AV-2026-0001",
    ]  # fmt: skip


def test_customer_number_and_issue_date_filters(mcp: Mcp) -> None:
    assert numbers(mcp.call("list_customer_invoices", customer_id="3")) == ["FAC-2026-0003", "AV-2026-0001"]
    assert numbers(mcp.call("list_customer_invoices", number="FAC-2026-0004")) == ["FAC-2026-0004"]
    june = mcp.call("list_customer_invoices", issued_from="2026-06-01", issued_to="2026-06-30")
    assert numbers(june) == ["FAC-2026-0003", "AV-2026-0001", "FAC-2026-0004"]


def test_the_date_range_is_what_pennylane_is_asked_and_the_rest_is_kept_here(mcp: Mcp) -> None:
    mcp.call("list_customer_invoices", issued_from="2026-06-01", customer_id="3", payment_status="unpaid")
    asked = [r for r in mcp.fake.requests if r.url.path.endswith("/customer_invoices")]
    assert asked and all(
        r.url.params["filter"] == '[{"field":"date","operator":"gteq","value":"2026-06-01"}]' for r in asked
    )


def test_a_credit_note_is_an_invoice_with_negative_amounts(mcp: Mcp) -> None:
    note = mcp.call("list_customer_invoices", number="AV-2026-0001")["invoices"][0]
    assert (note["total_incl_tax"], note["amount_remaining"], note["state"]) == ("-1200.00", "-1200.00", "issued")


def test_a_reference_is_not_supported_rather_than_approximated(mcp: Mcp) -> None:
    assert mcp.error("list_customer_invoices", reference="PO-1").startswith("not_supported: ")


def test_get_customer_invoice_has_its_lines_and_their_tax_rate_computed(mcp: Mcp) -> None:
    invoice = mcp.call("get_customer_invoice", invoice_id="1")["invoice"]
    assert invoice["customer"] == {"id": "1", "name": "Lumina Retail"} and invoice["number"] == "FAC-2026-0001"
    assert [(line["quantity"], line["unit_price"], line["amount"], line["tax_rate"]) for line in invoice["lines"]] == [
        ("5", "1000.00", "5000.00", "20"), ("5", "1000.00", "5000.00", "20"),
    ]  # fmt: skip


def test_an_individual_customer_is_named_from_first_and_last_name(mcp: Mcp) -> None:
    assert mcp.call("get_customer_invoice", invoice_id="8")["invoice"]["customer"]["name"] == "Camille Roux"


@pytest.mark.parametrize("tool", ["get_customer_invoice", "get_supplier_invoice", "get_supplier"])
@pytest.mark.parametrize("ident", ["999", "abc"])
def test_an_unknown_id_is_not_found(mcp: Mcp, tool: str, ident: str) -> None:
    key = "supplier_id" if tool == "get_supplier" else "invoice_id"
    assert mcp.error(tool, **{key: ident}).startswith("not_found: ")


def test_supplier_invoices_map_pennylanes_status_to_the_profiles(mcp: Mcp) -> None:
    page = mcp.call("list_supplier_invoices")
    assert [(i["number"], i["state"], i["payment_status"]) for i in page["invoices"]] == [
        ("VANCE-3", "cancelled", "unpaid"), ("MERLE-118", "validated", "unpaid"), ("BC-77", "validated", "paid"),
        ("CLD-9001", "validated", "partially_paid"), ("MERLE-119", "draft", "unpaid"),
    ]  # fmt: skip
    assert (
        page["invoices"][1]["supplier"] == {"id": "1", "name": "Studio Merle"} and page["invoices"][1]["has_document"]
    )


def test_the_november_freelance_story_of_the_profile(mcp: Mcp) -> None:
    page = mcp.call("list_supplier_invoices", issued_from="2026-06-01", issued_to="2026-06-30", payment_status="unpaid")
    assert [(i["id"], i["supplier"]["name"], i["total_incl_tax"], i["amount_remaining"]) for i in page["invoices"]] == [
        ("1", "Studio Merle", "4680.00", "4680.00")
    ]


def test_supplier_invoice_filters(mcp: Mcp) -> None:
    assert numbers(mcp.call("list_supplier_invoices", supplier_id="1")) == ["MERLE-118", "MERLE-119"]
    assert numbers(mcp.call("list_supplier_invoices", state="validated", overdue_on="2026-07-15")) == ["MERLE-118"]
    assert numbers(mcp.call("list_supplier_invoices", number="BC-77")) == ["BC-77"]


def test_get_supplier_invoice_has_its_lines(mcp: Mcp) -> None:
    invoice = mcp.call("get_supplier_invoice", invoice_id="1")["invoice"]
    assert invoice["total_incl_tax"] == "4680.00" and len(invoice["lines"]) == 2


def test_an_unknown_accounting_status_is_said_not_guessed(mcp: Mcp) -> None:
    mcp.fake.data["supplier_invoices"][0]["accounting_status"] = "brand_new"
    assert mcp.error("list_supplier_invoices").startswith("backend_error: ")


def test_suppliers_by_name_then_id_without_the_archived(mcp: Mcp) -> None:
    page = mcp.call("list_suppliers")
    assert [s["name"] for s in page["suppliers"]] == ["Bureau & Cie", "Cloudora", "Studio Merle"]
    assert [s["name"] for s in mcp.call("list_suppliers", include_archived=True)["suppliers"]][0] == "Atelier Vance"


def test_supplier_filters(mcp: Mcp) -> None:
    assert [s["id"] for s in mcp.call("list_suppliers", name="merle")["suppliers"]] == ["1"]
    assert [s["id"] for s in mcp.call("list_suppliers", registration_number="538.271-602")["suppliers"]] == ["2"]
    assert [s["id"] for s in mcp.call("list_suppliers", country="be")["suppliers"]] == ["3"]


def test_a_supplier_has_no_bank_field_and_its_address_is_split(mcp: Mcp) -> None:
    supplier = mcp.call("get_supplier", supplier_id="1")["supplier"]
    assert supplier == {
        "id": "1", "name": "Studio Merle", "status": "active", "registration_number": "538 271 601",
        "vat_number": "FR68538271601", "email": "accounts1@example.test", "address_line": "1 rue de la Convention",
        "city": "Nantes", "postal_code": "44100", "country": "FR",
    }  # fmt: skip


def test_unreconciled_transactions_are_newest_first_signed_and_name_the_counterparty(mcp: Mcp) -> None:
    page = mcp.call("list_unreconciled_transactions")
    assert [(t["id"], t["amount"], t["direction"]) for t in page["transactions"]] == [
        ("6", "-36.00", "debit"), ("5", "-4680.00", "debit"), ("4", "1500.00", "credit"), ("3", "9600.00", "credit"),
    ]  # fmt: skip
    by_id = {t["id"]: t for t in page["transactions"]}
    assert by_id["5"]["counterparty_name"] == "Studio Merle" and by_id["3"]["counterparty_name"] == "Groupe Ardentes"
    assert "counterparty_name" not in by_id["4"]


def test_unreconciled_filters(mcp: Mcp) -> None:
    credits = mcp.call("list_unreconciled_transactions", direction="credit")["transactions"]
    assert [t["id"] for t in credits] == ["4", "3"]
    big = mcp.call("list_unreconciled_transactions", min_amount="4680.00")["transactions"]
    assert [t["id"] for t in big] == ["5", "3"]  # absolute, inclusive
    window = mcp.call("list_unreconciled_transactions", **{"from": "2026-07-09", "to": "2026-07-10"})
    assert [t["id"] for t in window["transactions"]] == ["5", "4"]


def test_receipts_are_the_credits_with_their_allocations(mcp: Mcp) -> None:
    page = mcp.call("list_receipts")
    by_id = {r["id"]: r for r in page["receipts"]}
    assert set(by_id) == {"1", "2", "3", "4", "8"} and [r["id"] for r in page["receipts"]][:2] == ["4", "3"]
    assert by_id["2"]["allocations"] == [{"customer_invoice_id": "3", "amount": "3000.00"}]
    assert by_id["1"]["allocations"] == [{"customer_invoice_id": "1", "amount": "12000.00"}]
    assert by_id["3"]["reconciled"] is False and by_id["3"]["allocations"] == []


def test_receipt_filters(mcp: Mcp) -> None:
    assert [r["id"] for r in mcp.call("list_receipts", reconciled=False)["receipts"]] == ["4", "3"]
    assert [r["id"] for r in mcp.call("list_receipts", customer_id="3")["receipts"]] == ["2"]
    assert [r["id"] for r in mcp.call("list_receipts", customer_invoice_id="3")["receipts"]] == ["2"]
    assert [r["id"] for r in mcp.call("list_receipts", **{"from": "2026-07-01", "to": "2026-07-06"})["receipts"]] == [
        "2",
        "8",
    ]


def test_a_receipt_of_an_unknown_invoice_is_refused(mcp: Mcp) -> None:
    assert mcp.error("list_receipts", customer_invoice_id="999").startswith("refused: ")


def test_receipts_do_not_include_money_going_out(mcp: Mcp) -> None:
    assert not {"5", "6", "7"} & {r["id"] for r in mcp.call("list_receipts")["receipts"]}
