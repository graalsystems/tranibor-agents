# SPDX-License-Identifier: Apache-2.0
"""The card payments of Pennylane's business account, and their receipt: what a person's automation reads (core ADR
0334) to record them as expense lines.

Measured on API v2: there is no card object and no card filter; a movement paid with one of Pennylane's cards carries
`pro_account_expense = {employee, card_masked_number}`; only `date` and `bank_account_id` (the argument `account_id`) are filtered by Pennylane; a
movement has no VAT, its matched supplier invoice has; that invoice's `public_file_url` lives about 30 minutes. The
fake company has four card payments (ids 9 to 12), two cards, two cardholders, two bank accounts.
"""

from __future__ import annotations

import json

import pytest

from .conftest import Mcp


def ids(answer: dict[str, object]) -> list[str]:
    return [e["id"] for e in answer["expenses"]]  # type: ignore[attr-defined, index]


def test_only_the_payments_of_pennylane_cards_by_date_then_id(mcp: Mcp) -> None:
    answer = mcp.call("list_card_expenses")
    assert ids(answer) == ["9", "10", "11", "12"] and answer["total"] == 4 and answer["next_cursor"] is None
    toll = answer["expenses"][0]
    assert toll == {
        "id": "9",
        "date": "2026-07-15",
        "amount": "18.40",
        "currency": "EUR",
        "direction": "debit",
        "label": "CB PEAGE A10",
        "card": "**** **** **** 4242",
        "categories": ["Déplacements"],
        "employee": {"id": "31", "name": "Alex Moreau"},
        "matched_supplier_invoices": 0,
        "receipt": False,
    }


def test_the_categories_the_supplier_and_whether_a_receipt_is_there(mcp: Mcp) -> None:
    by_id = {e["id"]: e for e in mcp.call("list_card_expenses")["expenses"]}
    assert by_id["10"]["categories"] == ["Logiciels", "Abonnements"]  # in Pennylane's order, each once
    assert by_id["10"]["supplier"] == {"id": "3", "name": "Cloudora"} and by_id["10"]["receipt"] is True
    assert by_id["11"]["categories"] == [] and "supplier" not in by_id["11"] and by_id["11"]["receipt"] is True
    assert "supplier" not in by_id["9"] and by_id["9"]["receipt"] is False


def test_the_suppliers_are_read_only_when_a_row_of_the_page_names_one(mcp: Mcp) -> None:
    mcp.call("list_card_expenses", cards=["1881"])
    assert not [r for r in mcp.fake.requests if r.url.path.endswith("/suppliers")]
    mcp.call("list_card_expenses")
    assert len([r for r in mcp.fake.requests if r.url.path.endswith("/suppliers")]) == 1


def test_the_vat_is_the_matched_invoices_when_its_total_is_the_payment(mcp: Mcp) -> None:
    by_id = {e["id"]: e for e in mcp.call("list_card_expenses")["expenses"]}
    assert by_id["10"]["vat_amount"] == "200.00"
    assert by_id["10"]["invoice"] == {
        "id": "3",
        "number": "CLD-9001",
        "total_incl_tax": "1200.00",
        "vat_amount": "200.00",
        "has_document": True,
    }
    # An invoice of another total: shown, but its VAT is not the payment's.
    assert by_id["11"]["invoice"]["total_incl_tax"] == "4800.00" and "vat_amount" not in by_id["11"]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"cards": ["4242"]}, ["9", "10", "12"]),
        ({"cards": ["**** 1881"]}, ["11"]),
        ({"cards": ["XXXX XXXX XXXX 1881", "4242"]}, ["9", "10", "11", "12"]),
        ({"employee_id": "32"}, ["11"]),
        ({"from": "2026-07-16", "to": "2026-07-16"}, ["10", "11"]),
        ({"account_id": "2"}, ["12"]),
        ({"cards": ["0000"]}, []),
    ],
)
def test_the_filters(mcp: Mcp, arguments: dict[str, object], expected: list[str]) -> None:
    assert ids(mcp.call("list_card_expenses", **arguments)) == expected


def test_pennylane_filters_the_date_and_the_bank_account_and_the_rest_is_filtered_here(mcp: Mcp) -> None:
    mcp.call("list_card_expenses", **{"from": "2026-07-01", "to": "2026-07-31", "account_id": "1"})
    sent = [r for r in mcp.fake.requests if r.url.path.endswith("/transactions")]
    assert sent and json.loads(sent[0].url.params["filter"]) == [
        {"field": "date", "operator": "gteq", "value": "2026-07-01"},
        {"field": "date", "operator": "lteq", "value": "2026-07-31"},
        {"field": "bank_account_id", "operator": "eq", "value": "1"},
    ]


def test_only_the_pages_rows_cost_a_matched_invoices_call(mcp: Mcp) -> None:
    first = mcp.call("list_card_expenses", limit=2)
    assert ids(first) == ["9", "10"] and first["total"] == 4
    assert len([r for r in mcp.fake.requests if r.url.path.endswith("/matched_invoices")]) == 2
    rest = mcp.call("list_card_expenses", limit=2, cursor=first["next_cursor"])
    assert ids(rest) == ["11", "12"] and rest["next_cursor"] is None
    assert mcp.error("list_card_expenses", cards=["4242"], cursor=first["next_cursor"]).startswith(
        "refused: bad_cursor"
    )


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"cards": []}, "refused: `cards` is a list"),
        ({"cards": ["12"]}, "refused: each of `cards`"),
        ({"account_id": "main"}, "refused: `account_id`"),
        ({"from": "2026-07-20", "to": "2026-07-01"}, "refused: `from` is after `to`"),
        ({"from": "15/07/2026"}, "refused: `from` is a date"),
        ({"limit": 0}, "refused: "),
    ],
)
def test_a_bad_question_is_refused(mcp: Mcp, arguments: dict[str, object], expected: str) -> None:
    assert mcp.error("list_card_expenses", **arguments).startswith(expected)


def test_the_receipt_is_the_matched_invoices_short_lived_link(mcp: Mcp) -> None:
    assert mcp.call("get_card_expense_receipt", expense_id="10") == {
        "expense_id": "10",
        "documents": [
            {
                "invoice_id": "3",
                "number": "CLD-9001",
                "filename": "CLD-9001.pdf",
                "url": "https://files.example.test/CLD-9001.pdf",
            }
        ],
        "url_valid_minutes": 30,
    }
    assert mcp.call("get_card_expense_receipt", expense_id="9")["documents"] == []


def test_a_receipt_is_only_for_a_card_payment(mcp: Mcp) -> None:
    assert mcp.error("get_card_expense_receipt", expense_id="7").startswith("not_found: ")  # a transfer
    assert mcp.error("get_card_expense_receipt", expense_id="999").startswith("not_found: ")
    assert mcp.error("get_card_expense_receipt", expense_id="abc").startswith("not_found: ")


def test_the_other_reads_do_not_change_with_the_card_payments(mcp: Mcp) -> None:
    """A card payment is reconciled and a debit: neither an unreconciled movement nor a receipt."""
    assert not {"9", "10", "11", "12"} & {t["id"] for t in mcp.call("list_unreconciled_transactions")["transactions"]}
    assert not {"9", "10", "11", "12"} & {r["id"] for r in mcp.call("list_receipts")["receipts"]}


def test_a_matched_invoice_is_a_reference_read_at_its_own_path(mcp: Mcp) -> None:
    """Pennylane's `matched_invoices` lists `{id, type, url}`, not the invoices (measured 2026-12-22: read as the
    invoices, every matched card payment of a real account looked unmatched, with no receipt and no VAT)."""
    by_id = {e["id"]: e for e in mcp.call("list_card_expenses")["expenses"]}
    assert by_id["10"]["matched_supplier_invoices"] == 1 and by_id["10"]["receipt"] is True
    assert by_id["10"]["invoice"]["id"] == "3"
    read = [r.url.path for r in mcp.fake.requests]
    assert any(p.endswith("/supplier_invoices/3") for p in read)
    assert not any(p.endswith("/supplier_invoices/1") for p in read)  # only the invoices a page's row names
