# SPDX-License-Identifier: Apache-2.0
"""No salary, no bank detail, no medical detail (PROFILE.md): the floors, proved on every tool."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tranibor_lucca import guard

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
        "iban", "IBAN", "bic", "swift", "bank_account", "bankName", "account-number", "routing_number", "sort_code",
        "bsb", "payment_details", "rib",
    ],
)  # fmt: skip
def test_an_argument_named_like_a_bank_detail_is_refused_before_anything_is_read(mcp: Mcp, name: str) -> None:
    error = mcp.error("list_movements", **{name: "x"})
    assert error.startswith("refused: ") and "bank detail" in error
    assert mcp.fake.requests == [], "Lucca was called"


@pytest.mark.parametrize("iban", IBANS)
def test_a_text_shaped_like_an_iban_is_refused_as_an_argument(mcp: Mcp, iban: str) -> None:
    error = mcp.error("list_absences", email=f"x {iban}", **{"from": "2026-11-01"})
    assert error.startswith("refused: ") and "bank detail" in error


def test_the_refusal_is_the_same_on_every_tool(mcp: Mcp) -> None:
    for tool, arguments in CALLS:
        assert "bank detail" in mcp.error(tool, **{**arguments, "iban": "x"}), tool
    assert "bank detail" in mcp.error("list_leave_balances", iban="x")


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=lambda v: v if isinstance(v, str) else "")
def test_nothing_private_comes_out_of_any_tool(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    text = json.dumps(mcp.call(tool, **arguments))
    assert not re.search(
        r"iban|\bbic\b|\brib\b|swift|FR76\s?3000|insurance|birth|remuneration|chemotherapy", text, re.I
    )
    assert not guard.has_iban(text)


def test_an_iban_typed_into_a_pay_label_is_redacted_not_dropped(mcp: Mcp) -> None:
    flat_fee = next(v for v in mcp.call("list_pay_variables", period="2026-11")["variables"] if v["id"] == "4")
    assert flat_fee["label"] == "Remote work flat fee [redacted]"


def test_the_users_private_fields_are_never_asked_for(mcp: Mcp) -> None:
    mcp.call("list_absences", **{"from": "2026-11-01", "to": "2026-11-30"})
    mcp.call("list_movements")
    asked = {r.url.params["fields"] for r in mcp.fake.requests if r.url.path == "/api/v3/users"}
    assert asked and all(
        not re.search(r"iban|bic|rib|bank|insurance|birth|remuneration|personal", f, re.I) for f in asked
    ), asked


def test_private_keys_are_dropped_as_the_answer_is_read_so_no_snapshot_holds_one(mcp: Mcp) -> None:
    """The fake serves the whole user to a client that forgets `fields`: the strip is the second lock."""
    from tranibor_lucca.fake import FakeLucca

    class Greedy(FakeLucca):
        def _answer(self, params, rows):  # type: ignore[no-untyped-def]
            return super()._answer({k: v for k, v in params.items() if k != "fields"}, rows)

    mcp.runtime.lucca._http._transport = __import__("httpx").MockTransport(Greedy())
    mcp.call("list_movements")
    held = json.dumps(mcp.runtime.hr._snapshots)
    assert not re.search(r"iban|rib|insurance|birth|remuneration|FR76", held, re.I), held


def test_without_the_strip_a_greedy_answer_would_leave_the_iban_in_memory(
    mcp: Mcp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test above is sensitive: take the strip away and the same check finds the IBAN in memory."""
    import httpx

    from tranibor_lucca import client
    from tranibor_lucca.fake import FakeLucca

    class Greedy(FakeLucca):
        def _answer(self, params, rows):  # type: ignore[no-untyped-def]
            return super()._answer({k: v for k, v in params.items() if k != "fields"}, rows)

    monkeypatch.setattr(client, "strip_private_keys", lambda value: value)
    mcp.runtime.lucca._http._transport = httpx.MockTransport(Greedy())
    mcp.call("list_movements")
    assert "FR7630006000011234567890189" in json.dumps(mcp.runtime.hr._snapshots)


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Remote work flat fee", True),
        ("FR68538271601", True),
        ("REF 2026 0710 0042", True),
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
    result = mcp.raw("tools/call", {"name": "list_movements", "arguments": {"bic": "BNPAFRPP"}})["result"]
    assert result["isError"] and result["content"][0]["text"].startswith(
        "Error executing tool list_movements: refused: "
    )
