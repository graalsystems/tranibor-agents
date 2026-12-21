# SPDX-License-Identifier: Apache-2.0
"""The server on `pennylane-mock`: a realistic Pennylane API v2 (the OpenAPI's shapes, Boreal Conseil's 60 + 34 invoices).

The mock is a separate project and is not a dependency: these tests run where it is importable
(`uv pip install -e <pennylane-mock>`), and are skipped everywhere else, CI included. They are the realism check the
fake cannot give: pagination by the real cursor at 100 rows a page, 60 customer invoices that need a second scan page,
the dialect's strings, drafts, a credit note, three deliberately unreconciled bank lines, and bank fields on every
supplier and customer.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

os.environ.setdefault("PENNYLANE_MOCK_EVOLUTION_ENABLED", "false")
mock = pytest.importorskip("pennylane_mock")

from tranibor_pennylane import guard  # noqa: E402
from tranibor_pennylane.books import Books  # noqa: E402
from tranibor_pennylane.client import Pennylane  # noqa: E402
from tranibor_pennylane.errors import Failure  # noqa: E402

from .test_descriptor import validator  # noqa: E402

TOKEN = "mock-pennylane-token"


@pytest.fixture
async def books() -> AsyncIterator[Books]:
    mock.state.reset(seed=42)
    transport = httpx.ASGITransport(app=mock.app)
    pennylane = Pennylane(TOKEN, transport)
    yield Books(pennylane, instance="mock")
    await pennylane.aclose()


def inside_the_profile(tool: str, answer: dict[str, Any]) -> None:
    assert not [e.message for e in validator(tool).iter_errors(answer)]


async def test_the_company_is_boreal_conseil(books: Books) -> None:
    answer = await books.get_provider()
    inside_the_profile("get_provider", answer)
    assert answer["entity"] == "Boréal Conseil"


async def test_every_customer_invoice_is_served_across_the_scan_pages_and_fits_the_profile(books: Books) -> None:
    everything = await books.list_customer_invoices(state="draft")
    issued = await books.list_customer_invoices()
    cancelled = await books.list_customer_invoices(state="cancelled")
    assert (everything["total"], issued["total"], cancelled["total"]) == (3, 57, 0)  # 60 in the mock: 3 drafts
    page = await books.list_customer_invoices(limit=100)
    assert len(page["invoices"]) == 57 and page["next_cursor"] is None
    inside_the_profile("list_customer_invoices", page)
    credit_notes = [i for i in page["invoices"] if i["total_incl_tax"].startswith("-")]
    assert len(credit_notes) == 1
    assert {i["payment_status"] for i in page["invoices"]} == {"paid", "unpaid"}


async def test_the_scan_reads_the_mocks_real_cursor_with_the_filter_replayed(books: Books) -> None:
    mock.state.reset(seed=42)
    page = await books.list_customer_invoices(issued_from="2026-06-01", issued_to="2026-06-30", limit=100)
    assert page["total"] and all("2026-06-01" <= i["issue_date"] <= "2026-06-30" for i in page["invoices"])


async def test_a_customer_invoice_has_lines_and_a_named_customer(books: Books) -> None:
    answer = await books.get_customer_invoice(invoice_id="60")
    inside_the_profile("get_customer_invoice", answer)
    assert answer["invoice"]["number"] == "FAC-2026-0060" and answer["invoice"]["lines"][0]["tax_rate"] == "20"
    assert answer["invoice"]["customer"]["name"]


async def test_every_supplier_invoice_state_of_the_mock_is_mapped(books: Books) -> None:
    page = await books.list_supplier_invoices(limit=100)
    inside_the_profile("list_supplier_invoices", page)
    assert page["total"] == 34 and {i["state"] for i in page["invoices"]} == {"validated"}
    assert {i["payment_status"] for i in page["invoices"]} == {"paid", "unpaid"}
    one = await books.get_supplier_invoice(invoice_id="34")
    inside_the_profile("get_supplier_invoice", one)


async def test_the_three_unreconciled_lines_of_the_dataset_are_the_unreconciled_transactions(books: Books) -> None:
    page = await books.list_unreconciled_transactions()
    inside_the_profile("list_unreconciled_transactions", page)
    assert page["total"] == 3 and {t["direction"] for t in page["transactions"]} == {"credit"}
    assert [t["id"] for t in page["transactions"]] == ["75", "74", "73"]  # the dataset's orphans, newest first


async def test_receipts_are_the_credits_and_the_reconciled_ones_say_what_they_settle(books: Books) -> None:
    page = await books.list_receipts(reconciled=True, limit=5)
    inside_the_profile("list_receipts", page)
    assert page["total"] > 3 and page["receipts"][0]["allocations"]
    assert {r["id"] for r in (await books.list_receipts(reconciled=False))["receipts"]} == {"73", "74", "75"}


async def test_suppliers_carry_no_bank_field_though_the_mock_serves_one(books: Books) -> None:
    raw = await books.pl.get("/suppliers")
    assert all("iban" not in item for item in raw["items"]), "the client dropped it"
    mock.state.reset(seed=42)
    page = await books.list_suppliers()
    inside_the_profile("list_suppliers", page)
    assert page["total"] == 5
    text = json.dumps([page, await books.get_supplier(supplier_id="5")])
    assert not guard.has_iban(text) and "iban" not in text.lower()


async def test_the_mocks_401_and_404_are_typed(books: Books) -> None:
    with pytest.raises(Failure) as unknown:
        await books.get_customer_invoice(invoice_id="999999")
    assert unknown.value.code == "not_found"
    with pytest.raises(Failure) as bad:
        await Books(Pennylane("not-the-token", httpx.ASGITransport(app=mock.app)), instance="x").get_provider()
    assert bad.value.code == "backend_error" and "401" in str(bad.value)


async def test_a_token_without_a_scope_gets_the_scope_named(books: Books, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mock.settings, "scopes", frozenset(s for s in mock.settings.scopes if s != "customers:readonly")
    )
    with pytest.raises(Failure) as failure:
        await books.list_customer_invoices()
    assert failure.value.code == "backend_error" and "customers:readonly" in str(failure.value)


def _mock_has_card_payments() -> bool:
    major, minor = (int(part) for part in str(getattr(mock, "__version__", "0.0")).split(".")[:2])
    return (major, minor) >= (0, 4)


@pytest.mark.skipif(not _mock_has_card_payments(), reason="pennylane-mock before 0.4.0 has no card payment")
async def test_the_card_payments_of_the_business_account_with_their_vat_and_receipt(books: Books) -> None:
    everything = await books.list_card_expenses(limit=100)
    assert not [e.message for e in validator("list_card_expenses").iter_errors(everything)]
    assert everything["total"] == 10 and {e["card"][-4:] for e in everything["expenses"]} == {"4242", "1881"}
    one_card = await books.list_card_expenses(cards=["4242"], **{"from": "2026-03-01", "to": "2026-05-31"})
    assert [e["date"] for e in one_card["expenses"]] == ["2026-03-25", "2026-04-30", "2026-05-28"]
    assert {(e["amount"], e["vat_amount"], e["direction"]) for e in one_card["expenses"]} == {
        ("408.00", "68.00", "debit")
    }
    on_account = await books.list_card_expenses(account_id="1", limit=100)
    assert on_account["total"] == 10 and (await books.list_card_expenses(account_id="2"))["total"] == 0
    receipt = await books.get_card_expense_receipt(expense_id=one_card["expenses"][0]["id"])
    assert not [e.message for e in validator("get_card_expense_receipt").iter_errors(receipt)]
    (document,) = receipt["documents"]
    assert document["url"].startswith("https://") and document["number"].startswith("SOF-2026-03")


def _mock_has_card_categories() -> bool:
    major, minor = (int(part) for part in str(getattr(mock, "__version__", "0.0")).split(".")[:2])
    return (major, minor) >= (0, 5)


@pytest.mark.skipif(not _mock_has_card_categories(), reason="pennylane-mock before 0.5.0 has no card category gap")
async def test_a_card_payments_categories_supplier_and_receipt_as_the_mock_serves_them(books: Books) -> None:
    everything = await books.list_card_expenses(limit=100)
    assert not [e.message for e in validator("list_card_expenses").iter_errors(everything)]
    by_card: dict[str, list[dict[str, Any]]] = {}
    for expense in everything["expenses"]:
        by_card.setdefault(expense["card"][-4:], []).append(expense)
    # One card's payments are categorised, the other's are not (as about half of the real ones).
    assert all(len(e["categories"]) == 1 for e in by_card["4242"])
    assert all(e["categories"] == [] for e in by_card["1881"])
    # Every payment but one names its supplier; one paid invoice has no file.
    assert len([e for e in everything["expenses"] if "supplier" not in e]) == 1
    assert all(e["supplier"]["name"] for e in everything["expenses"] if "supplier" in e)
    assert len([e for e in everything["expenses"] if not e["receipt"]]) == 1
