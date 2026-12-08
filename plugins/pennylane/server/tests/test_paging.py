# SPDX-License-Identifier: Apache-2.0
"""Paging: `limit` and `cursor`, the total, the order, and the snapshot a cursor points into."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from .conftest import Mcp, boot


def walk(mcp: Mcp, tool: str, key: str, **arguments: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pages, rows, cursor = [], [], None
    while True:
        page = mcp.call(tool, limit=2, **({"cursor": cursor} if cursor else {}), **arguments)
        pages.append(page)
        rows.extend(page[key])
        cursor = page["next_cursor"]
        if cursor is None:
            return pages, rows


@pytest.mark.parametrize(
    ("tool", "key"),
    [
        ("list_customer_invoices", "invoices"),
        ("list_supplier_invoices", "invoices"),
        ("list_suppliers", "suppliers"),
        ("list_receipts", "receipts"),
        ("list_unreconciled_transactions", "transactions"),
    ],
)
def test_paging_visits_every_row_once_in_the_same_order_as_one_big_page(mcp: Mcp, tool: str, key: str) -> None:
    whole = mcp.call(tool)
    pages, rows = walk(mcp, tool, key)
    assert [r["id"] for r in rows] == [r["id"] for r in whole[key]]
    assert len({r["id"] for r in rows}) == len(rows)
    assert {p["total"] for p in pages} == {whole["total"]} == {len(rows)}
    assert all(len(p[key]) <= 2 for p in pages) and pages[-1]["next_cursor"] is None


def test_the_pages_of_pennylane_are_followed_whatever_their_size(mcp: Mcp) -> None:
    mcp.fake.page_cap = 2  # Pennylane answers 2 rows a page: the server reads on until `has_more` is false
    assert [i["number"] for i in mcp.call("list_customer_invoices")["invoices"]][:3] == [
        "FAC-2026-0001",
        "FAC-2026-0002",
        "FAC-2026-0003",
    ]
    assert mcp.call("list_customer_invoices")["total"] == 7


def test_a_garbage_cursor_is_bad_cursor(mcp: Mcp) -> None:
    for cursor in ("garbage", "e30", "eyJvIjotMSwiayI6IngifQ", "AAAA"):
        assert mcp.error("list_suppliers", cursor=cursor).startswith("refused: bad_cursor"), cursor


def test_a_cursor_of_another_question_is_refused_not_applied(mcp: Mcp) -> None:
    cursor = mcp.call("list_customer_invoices", limit=2)["next_cursor"]
    assert mcp.error("list_customer_invoices", limit=2, cursor=cursor, payment_status="paid").startswith(
        "refused: bad_cursor"
    )
    assert mcp.error("list_supplier_invoices", limit=2, cursor=cursor).startswith("refused: bad_cursor")
    assert mcp.call("list_customer_invoices", limit=2, cursor=cursor)["invoices"]


def test_the_page_size_may_change_between_pages_the_cursor_is_a_position(mcp: Mcp) -> None:
    first = mcp.call("list_customer_invoices", limit=2)
    second = mcp.call("list_customer_invoices", limit=3, cursor=first["next_cursor"])
    assert [i["id"] for i in first["invoices"] + second["invoices"]] == ["1", "2", "3", "7", "4"]


@pytest.mark.parametrize("limit", [0, -1, 101, 1000])
def test_a_limit_outside_1_to_100_is_refused_never_clamped(mcp: Mcp, limit: int) -> None:
    assert mcp.error("list_suppliers", limit=limit).startswith("refused: ")


@pytest.mark.parametrize(
    "arguments",
    [
        {"issued_from": "2026-6-1"},
        {"issued_from": "yesterday"},
        {"issued_to": "2026-02-30"},
        {"due_before": "2026-07-15T00:00"},
    ],
)
def test_a_date_is_yyyy_mm_dd_and_real(mcp: Mcp, arguments: dict[str, Any]) -> None:
    assert mcp.error("list_customer_invoices", **arguments).startswith("refused: ")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_customer_invoices", {"state": "paid"}),
        ("list_customer_invoices", {"payment_status": "late"}),
        ("list_supplier_invoices", {"state": "issued"}),
        ("list_unreconciled_transactions", {"direction": "out"}),
        ("list_unreconciled_transactions", {"min_amount": "12,5"}),
        ("list_suppliers", {"name": ""}),
    ],
)
def test_an_argument_outside_the_profiles_values_is_refused(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    assert mcp.error(tool, **arguments).startswith("refused: ")


def test_paging_through_an_answer_reads_pennylane_once_then_again_when_the_snapshot_is_old() -> None:
    now = [1000.0]
    for mcp in boot(clock=lambda: now[0]):
        mcp.call("list_suppliers", limit=1)
        reads = len(mcp.fake.requests)
        cursor = mcp.call("list_suppliers", limit=1)["next_cursor"]
        mcp.call("list_suppliers", limit=1, cursor=cursor)
        assert len(mcp.fake.requests) == reads, "paging re-read Pennylane"
        now[0] += 31
        mcp.call("list_suppliers", limit=1, cursor=cursor)
        assert len(mcp.fake.requests) > reads, "an old snapshot was served"


def test_a_cursor_past_the_end_of_a_shorter_answer_is_refused(mcp: Mcp) -> None:
    cursor = mcp.call("list_suppliers", limit=2)["next_cursor"]
    mcp.fake.data["suppliers"] = mcp.fake.data["suppliers"][:1]
    mcp.runtime.books._snapshots.clear()
    assert mcp.error("list_suppliers", limit=2, cursor=cursor).startswith("refused: bad_cursor")


def test_the_scan_cap_makes_a_large_answer_not_supported() -> None:
    for mcp in boot():
        mcp.runtime.pennylane.max_scan_pages = 1
        mcp.fake.page_cap = 2
        error = mcp.error("list_customer_invoices")
        assert error.startswith("not_supported: more than 200 rows") or error.startswith(
            "not_supported: more than 100 rows"
        )


def _unused() -> Iterator[None]:  # pragma: no cover - keeps the import used when the suite is trimmed
    yield


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_customer_invoices", {"overdue_on": 20260715}),
        ("list_unreconciled_transactions", {"min_amount": 12}),
        ("list_receipts", {"reconciled": "yes"}),
        ("list_suppliers", {"include_archived": 1}),
        ("list_suppliers", {"limit": "10"}),
        ("list_suppliers", {"limit": True}),
    ],
)
def test_a_wrong_type_is_never_coerced_into_a_value(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    before = len(mcp.fake.requests)
    mcp.error(tool, **arguments)  # the SDK's own validation error: the call is not served
    assert len(mcp.fake.requests) == before
