# SPDX-License-Identifier: Apache-2.0
"""`purchases/purchases@1` on the fake: a business card's yearly purchase, and a month recorded on its payment once.

The fake's seed (`engines/purchases_fake.py`): `CB BOR AM 2026` (401) has its twelve scheduled payments; `CB BOR SL
2026` (402) has two payments in September, October filled in by hand and November recorded by this platform; `Office
rent 2026` (403) is not a card's.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from tranibor_boondmanager.errors import BackendError
from tranibor_boondmanager.pdf import text_of

from .conftest import World
from .profile_schema import validate_input, validate_output

TOLL = {
    "source_id": "tx-601",
    "date": "2026-12-04",
    "label": "CB MOTORWAY TOLL",
    "category": "Travel",
    "amount_excl_tax": "15.33",
    "vat_amount": "3.07",
    "amount_incl_tax": "18.40",
    "receipt": True,
}
HOTEL = {
    "source_id": "tx-602",
    "date": "2026-12-09",
    "label": "CB HOTEL DU PORT",
    "supplier": "Hotel du Port",
    "category": "",
    "amount_excl_tax": "110.00",
    "vat_amount": "11.00",
    "amount_incl_tax": "121.00",
    "receipt": True,
}


@pytest.fixture
def world(world: World) -> World:
    world.runtime.tools.today = lambda: date(2027, 1, 6)  # type: ignore[method-assign]
    return world


def _purchases(world: World) -> Any:
    assert world.runtime.fake_purchases is not None
    return world.runtime.fake_purchases


async def _record(world: World, **arguments: Any) -> dict[str, Any]:
    validate_input("record_card_month", {k: v for k, v in arguments.items() if k != "action_key"})
    answer = await world.mcp.call("record_card_month", **arguments)
    validate_output("record_card_month", answer)
    return answer


# ─────────────────────────────── reads ───────────────────────────────


async def test_the_settings_are_the_tenants_codes(world: World) -> None:
    settings = await world.mcp.call("get_purchase_settings")
    validate_output("get_purchase_settings", settings)
    assert {"id": "2", "label": "Paid - complete file"} in settings["payment_states"]
    assert {"id": "3", "label": "Card"} in settings["payment_methods"]
    assert {"id": "41", "label": "Management: expenses"} in settings["purchase_types"]
    assert [a["id"] for a in settings["agencies"]] == ["1", "2"]


async def test_the_card_purchases_of_a_year_with_their_payments(world: World) -> None:
    listing = await world.mcp.call("list_card_purchases", year=2026)
    validate_output("list_card_purchases", listing)
    assert [p["title"] for p in listing["purchases"]] == ["CB BOR AM 2026", "CB BOR SL 2026"]
    am, sl = listing["purchases"]
    assert am["type"] == {"id": "41", "label": "Management: expenses"} and am["agency"] == {
        "id": "1",
        "name": "Head office",
    }
    assert am["forecast_excl_tax"] == "1500.00" and (am["start_date"], am["end_date"]) == ("2026-01-01", "2026-12-31")
    assert len(am["payments"]) == 12 and am["payments"][0] == {
        "id": "5001",
        "month": "2026-01",
        "date": "2026-01-01",
        "state": {"id": "3", "label": "Scheduled (upcoming)"},
        "amount_excl_tax": "1500.00",
        "amount_incl_tax": "1800.00",
        "number": None,
        "files": 0,
        "recorded_by_tranibor": False,
    }
    by_month = {}
    for payment in sl["payments"]:
        by_month.setdefault(payment["month"], []).append(payment)
    assert len(by_month["2026-09"]) == 2
    assert by_month["2026-10"][0]["number"] == "NA" and by_month["2026-10"][0]["recorded_by_tranibor"] is False
    assert by_month["2026-11"][0]["recorded_by_tranibor"] is True
    assert (await world.mcp.call("list_card_purchases", year=2027))["purchases"] == []


async def test_one_month_one_agency_and_another_prefix(world: World) -> None:
    december = await world.mcp.call("list_card_purchases", year=2026, month="2026-12")
    assert all(len(p["payments"]) == 1 and p["payments"][0]["month"] == "2026-12" for p in december["purchases"])
    assert (await world.mcp.call("list_card_purchases", year=2026, agency_id="2"))["total"] == 0
    rent = await world.mcp.call("list_card_purchases", year=2026, title_prefix="office")
    assert [p["id"] for p in rent["purchases"]] == ["403"]
    page = await world.mcp.call("list_card_purchases", year=2026, limit=1)
    assert page["total"] == 2 and page["next_cursor"]
    second = await world.mcp.call("list_card_purchases", year=2026, limit=1, cursor=page["next_cursor"])
    assert [p["id"] for p in second["purchases"]] == ["402"] and second["next_cursor"] is None
    error = await world.mcp.error("list_card_purchases", year=2026, month="2027-01")
    assert error.startswith("refused: month 2027-01 is not in 2026")


# ─────────────────────────────── open_card_purchase ───────────────────────────────


async def test_next_years_purchase_is_opened_from_this_years_once(world: World) -> None:
    arguments = {"title": "CB BOR AM 2027", "year": 2027, "model_purchase_id": "401"}
    first = await world.mcp.call("open_card_purchase", **arguments, action_key="k-open")
    validate_output("open_card_purchase", first)
    assert first["outcome"] == "created" and len(first["payments"]) == 12
    assert first["payments"][11]["month"] == "2027-12" and first["payments"][11]["amount_excl_tax"] == "1500.00"
    created = _purchases(world).records[first["purchase_id"]]
    assert (created.type_id, created.agency_id, created.company_id, created.contact_id, created.main_manager_id) == (
        "41",
        "1",
        "90",
        "91",
        "12",
    )
    assert (created.subscription, created.payment_method, created.tax_rate, created.quantity) == ("1", "3", "20", "12")
    replay = await world.mcp.call("open_card_purchase", **arguments, action_key="k-open")
    assert replay["outcome"] == "already_there" and replay["purchase_id"] == first["purchase_id"]
    again = await world.mcp.call("open_card_purchase", **arguments, action_key="k-other")
    assert again["outcome"] == "already_there" and again["purchase_id"] == first["purchase_id"]
    assert [w["operation"] for w in _purchases(world).writes] == ["create_purchase"]


async def test_a_forecast_may_be_given_and_an_unknown_model_writes_nothing(world: World) -> None:
    opened = await world.mcp.call(
        "open_card_purchase",
        title="CB BOR SL 2027",
        year=2027,
        model_purchase_id="402",
        forecast_excl_tax="950",
        action_key="k1",
    )
    assert (
        opened["payments"][0]["amount_excl_tax"] == "950.00" and opened["payments"][0]["amount_incl_tax"] == "1140.00"
    )
    error = await world.mcp.error(
        "open_card_purchase", title="CB BOR XY 2027", year=2027, model_purchase_id="999", action_key="k2"
    )
    assert error.startswith("not_found: ")
    assert [w["operation"] for w in _purchases(world).writes] == ["create_purchase"]


# ─────────────────────────────── record_card_month ───────────────────────────────


async def test_a_month_is_recorded_on_its_scheduled_payment_with_its_recap(world: World) -> None:
    answer = await _record(world, purchase_id="401", month="2026-12", lines=[TOLL, HOTEL], action_key="k-dec")
    assert answer == {
        "purchase_id": "401",
        "payment_id": "5012",
        "month": "2026-12",
        "payment_created": False,
        "state": {"id": "2", "label": "Paid - complete file"},
        "amount_excl_tax": "139.40",
        "amount_incl_tax": "139.40",
        "lines": 2,
        "document_id": "701_proof",
        "outcome": "recorded",
    }
    fake = _purchases(world)
    written = await fake.payment("5012")
    assert written.number == "NA" and written.files == 1
    assert "CB HOTEL DU PORT" in (written.comments or "") and "[tranibor-action:" in (written.comments or "")
    document = fake.documents["701_proof"]
    assert document["name"] == "CB BOR AM--2026.12-139.40 Eur.pdf"
    content = document["content"]
    assert isinstance(content, bytes) and content.startswith(b"%PDF-1.4")
    text = text_of(content)
    assert text[0] == "Relevé carte 12/2026 - CB BOR AM 2026"
    assert any("CB MOTORWAY TOLL" in row and "oui" in row for row in text)
    assert any(row.startswith("Total (2 paiements)") and "139.40" in row for row in text)
    assert [w["operation"] for w in fake.writes] == ["update_payment", "attach_document"]


async def test_the_month_is_written_once_whatever_the_key(world: World) -> None:
    arguments = {"purchase_id": "401", "month": "2026-12", "lines": [TOLL]}
    first = await _record(world, **arguments, action_key="k1")
    replay = await _record(world, **arguments, action_key="k1")
    assert replay == first
    other = await _record(world, **arguments, action_key="k2")
    assert other["outcome"] == "already_there" and other["payment_id"] == first["payment_id"]
    assert other["reason"].startswith("already_recorded: ") and other["document_id"] is None
    assert len(_purchases(world).writes) == 2
    # The listing says so too.
    listing = await world.mcp.call("list_card_purchases", year=2026, month="2026-12")
    assert listing["purchases"][0]["payments"][0]["recorded_by_tranibor"] is True


async def test_a_missing_receipt_and_the_other_amounts(world: World) -> None:
    missing = {**HOTEL, "receipt": False}
    answer = await _record(
        world, purchase_id="401", month="2026-12", lines=[TOLL, missing], amounts="excl_and_incl", action_key="k"
    )
    assert answer["state"] == {"id": "5", "label": "Paid - invoice to retrieve"}
    assert (answer["amount_excl_tax"], answer["amount_incl_tax"]) == ("125.33", "139.40")
    content = _purchases(world).documents[answer["document_id"]]["content"]
    assert any(row.startswith("Total") and row.endswith("1 manquant") for row in text_of(content))  # type: ignore[arg-type]


async def test_the_callers_states_number_and_title_and_no_document(world: World) -> None:
    answer = await _record(
        world,
        purchase_id="401",
        month="2026-12",
        lines=[TOLL],
        state_complete="6",
        number="CARD-12",
        attach_recap=False,
        action_key="k",
    )
    assert answer["state"]["id"] == "6" and answer["document_id"] is None
    assert (await _purchases(world).payment("5012")).number == "CARD-12"
    named = await _record(
        world,
        purchase_id="401",
        month="2026-11",
        lines=[{**TOLL, "date": "2026-11-04"}],
        document_title="Recap",
        action_key="k2",
    )
    assert _purchases(world).documents[named["document_id"]]["name"] == "Recap.pdf"


async def test_a_month_typed_by_hand_is_refused_unless_replaced(world: World) -> None:
    october = {**TOLL, "date": "2026-10-04"}
    refused = await _record(world, purchase_id="402", month="2026-10", lines=[october], action_key="k1")
    assert refused["outcome"] == "refused" and refused["payment_id"] == "5110"
    assert refused["reason"].startswith("manual_entry: ") and "déjà saisi à la main" in refused["reason"]
    assert _purchases(world).writes == []
    replaced = await _record(
        world, purchase_id="402", month="2026-10", lines=[october], replace_manual=True, action_key="k2"
    )
    assert replaced["outcome"] == "recorded" and replaced["payment_id"] == "5110"


async def test_a_month_already_recorded_and_a_month_of_two_payments(world: World) -> None:
    november = await _record(
        world, purchase_id="402", month="2026-11", lines=[{**TOLL, "date": "2026-11-04"}], action_key="k1"
    )
    assert november["outcome"] == "already_there" and november["payment_id"] == "5111"
    september = await _record(
        world, purchase_id="402", month="2026-09", lines=[{**TOLL, "date": "2026-09-04"}], action_key="k2"
    )
    assert september["payment_id"] == "5109" and september["outcome"] == "recorded"


async def test_a_month_without_a_payment_gets_one(world: World) -> None:
    fake = _purchases(world)
    fake.by_purchase["401"] = [p for p in fake.by_purchase["401"] if p.month != "2026-12"]
    answer = await _record(world, purchase_id="401", month="2026-12", lines=[TOLL], action_key="k")
    assert answer["payment_created"] is True and answer["outcome"] == "recorded"
    created = await fake.payment(answer["payment_id"])
    assert (created.start_date, created.end_date) == ("2026-12-01", "2026-12-31")
    assert [w["operation"] for w in fake.writes] == ["create_payment", "attach_document"]


@pytest.mark.parametrize(
    ("lines", "extra", "expected"),
    [
        ([{**TOLL, "date": "2026-11-30"}], {}, "refused: date_outside_month"),
        ([{**TOLL, "amount_incl_tax": "18.41"}], {}, "refused: amounts_do_not_add_up"),
        ([TOLL, TOLL], {}, "refused: duplicate_source_id"),
        ([{**TOLL, "receipt": "yes"}], {}, "refused: line 1 receipt"),
        ([{**TOLL, "card": "4242"}], {}, "refused: line 1: unknown field 'card'"),
        (
            [{**TOLL, "amount_excl_tax": "-15.33", "vat_amount": "-3.07", "amount_incl_tax": "-18.40"}],
            {},
            "refused: negative_total",
        ),
        ([TOLL], {"state_complete": "9"}, "refused: unknown_state"),
        ([TOLL], {"amounts": "gross"}, "refused: amounts must be one of"),
        ([TOLL], {"document_title": "a/b"}, "refused: document_title"),
        ([{**TOLL, "label": "CB FR7630006000011234567890189"}], {}, "refused: "),
        ([], {}, "refused: no_lines"),
    ],
)
async def test_a_malformed_month_writes_nothing(
    lines: list[dict[str, Any]], extra: dict[str, Any], expected: str, world: World
) -> None:
    error = await world.mcp.error(
        "record_card_month", purchase_id="401", month="2026-12", lines=lines, action_key="k", **extra
    )
    assert error.startswith(expected), error
    assert _purchases(world).writes == []


async def test_a_refund_is_a_negative_line_and_the_total_stays_exact(world: World) -> None:
    refund = {
        **HOTEL,
        "source_id": "tx-603",
        "amount_excl_tax": "-10.00",
        "vat_amount": "-1.00",
        "amount_incl_tax": "-11.00",
    }
    answer = await _record(world, purchase_id="401", month="2026-12", lines=[TOLL, HOTEL, refund], action_key="k")
    assert answer["amount_incl_tax"] == "128.40"


async def test_an_unknown_purchase_and_a_write_without_a_key(world: World) -> None:
    assert (
        await world.mcp.error("record_card_month", purchase_id="999", month="2026-12", lines=[TOLL], action_key="k")
    ).startswith("not_found: ")
    assert (await world.mcp.error("record_card_month", purchase_id="401", month="2026-12", lines=[TOLL])).startswith(
        "refused: record_card_month needs an action_key"
    )
    assert _purchases(world).writes == []


async def test_a_failed_upload_says_the_month_is_recorded_and_a_new_proposal_is_already_there(world: World) -> None:
    fake = _purchases(world)

    async def broken(payment_id: str, filename: str, content: bytes) -> str | None:
        raise BackendError("BoondManager answered 500 on POST /documents")

    fake.attach_document = broken  # type: ignore[method-assign]
    error = await world.mcp.error(
        "record_card_month", purchase_id="401", month="2026-12", lines=[TOLL], action_key="k1"
    )
    assert error.startswith("backend_error: the payment 5012 of 2026-12 is recorded, but the recap PDF could not")
    again = await _record(world, purchase_id="401", month="2026-12", lines=[TOLL], action_key="k2")
    assert again["outcome"] == "already_there"


async def test_a_write_the_read_back_does_not_show_is_a_backend_error(world: World) -> None:
    fake = _purchases(world)
    original = fake.update_payment

    async def lossy(payment_id: str, write: Any) -> None:
        await original(payment_id, replace(write, comments="comments truncated by the system"))

    fake.update_payment = lossy  # type: ignore[method-assign]
    error = await world.mcp.error("record_card_month", purchase_id="401", month="2026-12", lines=[TOLL], action_key="k")
    assert error.startswith("backend_error: the payment 5012 read after the write does not hold this action's marker")
