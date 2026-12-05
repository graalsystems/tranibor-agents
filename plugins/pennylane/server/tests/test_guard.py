# SPDX-License-Identifier: Apache-2.0
"""No bank detail, in or out (PROFILE.md): the two floors, proved on every tool."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tranibor_pennylane import guard

from .conftest import Mcp
from .test_descriptor import CALLS

IBANS = (
    "FR7630006000011234567890189",
    "FR76 3000 6000 0112 3456 7890 189",
    "fr7630006000011234567890189",
    "BE68539007547034",
    "DE89 3704 0044 0532 0130 00",
)


@pytest.mark.parametrize(
    "name",
    [
        "iban",
        "IBAN",
        "bic",
        "swift",
        "bank_account",
        "bankName",
        "account-number",
        "routing_number",
        "sort_code",
        "bsb",
        "payment_details",
    ],
)
def test_an_argument_named_like_a_bank_detail_is_refused_before_anything_is_read(mcp: Mcp, name: str) -> None:
    before = len(mcp.fake.requests)
    error = mcp.error("list_suppliers", **{name: "x"})
    assert error.startswith("refused: ") and "bank detail" in error
    assert len(mcp.fake.requests) == before, "Pennylane was called"


@pytest.mark.parametrize("iban", IBANS)
def test_a_text_shaped_like_an_iban_is_refused_as_an_argument(mcp: Mcp, iban: str) -> None:
    error = mcp.error("list_suppliers", name=f"Studio {iban}")
    assert error.startswith("refused: ") and "bank detail" in error


def test_a_name_that_is_not_a_bank_detail_is_not_refused(mcp: Mcp) -> None:
    mcp.call("list_suppliers", name="FR68538271601")  # a French VAT number has 13 characters: not an IBAN
    mcp.call("list_customer_invoices", number="FAC-2026-0004")


def test_the_refusal_is_the_same_on_every_tool(mcp: Mcp) -> None:
    for tool, arguments in CALLS:
        assert "bank detail" in mcp.error(tool, **{**arguments, "iban": "x"}), tool


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=lambda v: v if isinstance(v, str) else "")
def test_nothing_shaped_like_a_bank_detail_comes_out_of_any_tool(
    mcp: Mcp, tool: str, arguments: dict[str, Any]
) -> None:
    text = json.dumps(mcp.call(tool, **arguments))
    assert not re.search(r"iban|\bbic\b|swift|FR76\s?3000|FR76\s?3000", text, re.IGNORECASE), text
    assert not guard.has_iban(text)


def test_an_iban_inside_a_label_is_redacted_not_dropped(mcp: Mcp) -> None:
    movement = next(t for t in mcp.call("list_unreconciled_transactions")["transactions"] if t["id"] == "5")
    assert movement["label"] == "PRLV STUDIO MERLE [redacted]"


def test_the_iban_and_billing_iban_pennylane_serves_never_reach_a_mapper() -> None:
    from tranibor_pennylane.client import strip_bank_keys

    row = {"id": 1, "iban": "x", "billing_iban": "y", "nested": [{"BIC": "z", "name": "ok"}], "bank_account": {"id": 3}}
    assert strip_bank_keys(row) == {"id": 1, "nested": [{"name": "ok"}]}


def test_the_bank_keys_are_dropped_as_the_answer_is_read_so_no_snapshot_holds_one(mcp: Mcp) -> None:
    mcp.call("list_suppliers")
    held = json.dumps(mcp.runtime.books._snapshots)
    assert "FR7630006000011234567890189" not in held and "iban" not in held.lower()


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("VIR SEPA LUMINA RETAIL FAC-2026-0001", True),
        ("FR68538271601", True),
        ("REF 2026 0710 0042", True),
        ("MERLE-118", True),
        ("FR7630006000011234567890189", False),
        ("paid to FR76 3000 6000 0112 3456 7890 189 today", False),
        ("GB82 WEST 1234 5698 7654 32", False),
    ],
)
def test_redaction_keeps_ordinary_text_and_removes_ibans(text: str, kept: bool) -> None:
    assert (guard.redact(text) == text) is kept
    assert guard.has_iban(text) is not kept


def test_a_bank_detail_in_an_http_request_never_reaches_the_tool(mcp: Mcp) -> None:
    """The MCP SDK would drop an undeclared argument in silence: the HTTP guard answers it instead."""
    result = mcp.raw("tools/call", {"name": "list_suppliers", "arguments": {"bic": "BNPAFRPP"}})["result"]
    assert result["isError"] and result["content"][0]["text"].startswith(
        "Error executing tool list_suppliers: refused: "
    )


def test_without_the_strip_the_snapshot_would_hold_the_iban(mcp: Mcp, monkeypatch: pytest.MonkeyPatch) -> None:
    """The test above is sensitive: take the strip away and the same check finds the IBAN in memory."""
    from tranibor_pennylane import client

    monkeypatch.setattr(client, "strip_bank_keys", lambda value: value)
    mcp.call("list_suppliers")
    assert "FR7630006000011234567890189" in json.dumps(mcp.runtime.books._snapshots)
    assert "iban" not in json.dumps(mcp.call("list_suppliers")).lower(), "the mappers and scrub still hold the line"
