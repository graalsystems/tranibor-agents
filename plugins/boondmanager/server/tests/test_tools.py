# SPDX-License-Identifier: Apache-2.0
"""The reads, over the seeded firm: the profile's mapping, its three scenes, and what is never returned."""

from __future__ import annotations

import json

import pytest

from tranibor_boondmanager.app import Runtime, build_server
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.fake import FakeBoond

from .conftest import Mcp


async def test_the_provider_names_the_agencies_as_entities(mcp: Mcp) -> None:
    provider = await mcp.call("get_provider")
    assert provider["provider"] == "boondmanager"
    assert [(e["id"], e["country"], e["currency"]) for e in provider["entities"]] == [
        ("1", "FR", "EUR"),
        ("2", "BE", "EUR"),
    ]


async def test_an_instance_limited_to_an_agency_serves_only_that_agency() -> None:
    settings = Settings.from_env({"BOONDMANAGER_FAKE": "1", "BOONDMANAGER_ENTITIES": "2"})
    mcp = Mcp(build_server(Runtime(settings)))
    assert [e["id"] for e in (await mcp.call("get_provider"))["entities"]] == ["2"]
    assert {p["entity_id"] for p in (await mcp.call("list_people"))["people"]} == {"2"}
    assert [o["id"] for o in (await mcp.call("list_orders"))["orders"]] == ["41"]
    assert "not_found" in await mcp.error("get_order", order_id="40")


async def test_people_are_sorted_by_name_and_the_inactive_are_left_out(mcp: Mcp) -> None:
    people = (await mcp.call("list_people"))["people"]
    assert [p["display_name"] for p in people] == sorted(p["display_name"] for p in people)
    assert "Noa Leroy" not in {p["display_name"] for p in people}
    everyone = (await mcp.call("list_people", include_inactive=True))["people"]
    assert {p["display_name"]: p["active"] for p in everyone}["Noa Leroy"] is False
    assert (await mcp.call("get_person", person_id="3"))["person"]["kind"] == "freelancer"
    assert [p["id"] for p in (await mcp.call("list_people", kind="freelancer"))["people"]] == ["3"]
    assert "not_found" in await mcp.error("get_person", person_id="999")


async def test_the_cursor_walks_the_whole_listing_and_belongs_to_its_query(mcp: Mcp) -> None:
    first = await mcp.call("list_people", limit=2)
    assert first["total"] == 5 and len(first["people"]) == 2
    seen = [p["id"] for p in first["people"]]
    cursor = first["next_cursor"]
    while cursor:
        page = await mcp.call("list_people", limit=2, cursor=cursor)
        seen += [p["id"] for p in page["people"]]
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == 5
    assert "refused" in await mcp.error("list_people", kind="employee", cursor=first["next_cursor"])
    assert "refused" in await mcp.error("list_people", cursor="not-a-cursor")
    assert "refused" in await mcp.error("list_people", limit=0)


async def test_clients_carry_their_contacts_and_prospects_are_not_clients(mcp: Mcp) -> None:
    clients = (await mcp.call("list_clients"))["clients"]
    assert [c["name"] for c in clients] == ["Brixel Logistics", "Lumen Retail"]
    lumen = (await mcp.call("get_client", client_id="10"))["client"]
    assert lumen["country"] == "FR" and [c["name"] for c in lumen["contacts"]] == ["Inès Fontaine"]


async def test_projects_and_orders_carry_what_remains_as_text(mcp: Mcp) -> None:
    projects = (await mcp.call("list_projects"))["projects"]
    assert {p["reference"] for p in projects} == {"PRJ-2026-001", "PRJ-2026-002"}
    order = (await mcp.call("get_order", order_id="41"))["order"]
    # The scene: an order with too little left.
    assert (order["amount"], order["invoiced"], order["remaining"]) == ("50000.00", "49000.00", "1000.00")
    closed = (await mcp.call("get_order", order_id="42"))["order"]
    assert closed["state"] == "closed" and closed["remaining"] == "0.00"


async def test_the_missing_timesheet_is_named(mcp: Mcp) -> None:
    listed = await mcp.call("list_timesheets", period="2026-11")
    assert listed["missing_person_ids"] == ["6"]
    states = {t["person_id"]: t["state"] for t in listed["timesheets"]}
    assert states == {"2": "validated", "3": "submitted", "4": "draft"}
    alex = next(t for t in listed["timesheets"] if t["person_id"] == "2")
    assert alex["worked_days"] == "15" and {line["kind"] for line in alex["lines"]} == {"work", "absence"}
    submitted = await mcp.call("list_timesheets", period="2026-11", state="submitted")
    assert [t["id"] for t in submitted["timesheets"]] == ["61"]
    assert (await mcp.call("get_timesheet", timesheet_id="61"))["timesheet"]["worked_days"] == "20"
    assert "refused" in await mcp.error("list_timesheets", period="2026-13")


async def test_deliveries_overlapping_a_period_and_the_cost_of_freelancers_only(mcp: Mcp) -> None:
    deliveries = (await mcp.call("list_deliveries", active_in="2026-11"))["deliveries"]
    assert {d["id"] for d in deliveries} == {"50", "51", "52", "53"}
    costs = {d["person_id"]: d["daily_cost"] for d in deliveries}
    # A salaried person's cost is payroll: only a freelancer's purchase price is returned.
    assert costs["3"] == "650.00" and costs["2"] is None
    assert {d["order_id"] for d in deliveries} == {"40", "41"}
    by_person = (await mcp.call("list_deliveries", person_id="6"))["deliveries"]
    assert [d["id"] for d in by_person] == ["53"]


async def test_invoices_drafts_last_and_their_amounts_as_text(mcp: Mcp) -> None:
    invoices = (await mcp.call("list_invoices"))["invoices"]
    assert [i["state"] for i in invoices] == ["issued", "paid", "draft"]
    draft = (await mcp.call("get_invoice", invoice_id="72"))["invoice"]
    assert draft["number"] is None and draft["issue_date"] is None
    assert (draft["amount"], draft["tax_amount"], draft["amount_incl_tax"]) == ("12750.00", "2550.00", "15300.00")
    assert [i["id"] for i in (await mcp.call("list_invoices", state="paid"))["invoices"]] == ["71"]


async def test_absences_carry_a_kind_and_never_the_reason_given(mcp: Mcp, fake: FakeBoond) -> None:
    absences = await mcp.call("list_absences", period="2026-11")
    assert {a["id"]: a["kind"] for a in absences["absences"]} == {
        "80": "paid_leave",
        "81": "sick_leave",
        "82": "reduced_hours",
    }
    text = json.dumps(absences)
    reasons = [a["attributes"]["title"] for a in fake.data["absences"] if a["attributes"]["title"]]
    assert reasons and not any(reason in text for reason in reasons)
    assert "title" not in text and "reason" not in text


async def test_the_expense_line_without_a_receipt(mcp: Mcp) -> None:
    lines = (await mcp.call("list_expense_lines", period="2026-11"))["lines"]
    receipts = {line["id"]: line["receipt_attached"] for line in lines}
    assert receipts == {"91": True, "92": True, "94": False}
    assert {line["amount_incl_tax"] for line in lines} >= {"46.88", "180.00"}
    assert {line["id"] for line in lines if line["rebillable"]} == {"92", "94"}
    lou = await mcp.call("list_expense_lines", period="2026-11", person_id="4")
    assert [line["id"] for line in lou["lines"]] == ["94"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("list_expense_lines", {"period": "2026-11", "rebillable": True}), ("get_person", {"person_id": "1", "x": 1})],
)
async def test_an_argument_the_tool_does_not_declare_is_refused_not_dropped(
    mcp: Mcp, fake: FakeBoond, tool: str, arguments: dict[str, object]
) -> None:
    before = len(fake.calls)
    assert "refused" in await mcp.error(tool, **arguments)
    assert len(fake.calls) == before


async def test_a_bank_detail_in_what_is_read_is_masked(mcp: Mcp) -> None:
    lines = (await mcp.call("list_expense_lines", period="2026-11"))["lines"]
    train = next(line for line in lines if line["id"] == "92")
    assert train["description"] == "Train Paris-Lille, refund to [bank detail removed]"
    assert "FR76" not in json.dumps(lines)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_people", {"name": "FR76 3000 6000 0112 3456 7890 189"}),
        ("list_clients", {"name": "BE68539007547034"}),
        ("create_invoice_draft", {"order_id": "40", "lines": [{"description": "x", "iban": "y"}]}),
        ("validate_expense_report", {"report_id": "90", "note": "pay to DE89 3704 0044 0532 0130 00"}),
    ],
)
async def test_a_bank_detail_in_an_argument_is_refused_before_anything_is_sent(
    mcp: Mcp, fake: FakeBoond, tool: str, arguments: dict[str, object]
) -> None:
    before = len(fake.calls)
    if tool.startswith(("create_", "validate_")):
        arguments = {**arguments, "action_key": "k-bank"}
    assert "refused" in await mcp.error(tool, **arguments)
    assert len(fake.calls) == before
