# SPDX-License-Identifier: Apache-2.0
"""The `api` engine against a BoondManager simulator in-process, and against respx where the simulator cannot serve.

The simulator (`boondmanager_mock`, installed by the developer, never a dependency of this server) is mounted
behind `httpx.ASGITransport`, so every HTTP request this engine sends is really served; a transport wrapper counts
the requests that reach it, which is how "nothing was sent" is proved. The simulator has no
`PUT /invoices/{id}/information`: the wrapper serves it (and its GET) the way the RAML describes, so the marker
that makes a draft findable again is exercised end to end. Without the simulator the file is skipped; the
respx tests at the end never need it.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.engines.api import ApiReader, ApiWriter, build_api_backends
from tranibor_boondmanager.engines.base import InvoiceLine, NewInvoice
from tranibor_boondmanager.engines.boond_client import JWT_HEADER_NAME, BoondClient, build_client_jwt
from tranibor_boondmanager.errors import (
    BackendError,
    Conflict,
    NotFound,
    NotSupported,
    RateLimited,
)
from tranibor_boondmanager.member import acting_with

os.environ.setdefault("BOOND_MOCK_ADMIN_ENABLED", "true")
os.environ.setdefault("BOOND_MOCK_EVOLUTION_INTERVAL", "3600")

SECRETS = {"user": "mock-user-token", "client": "mock-client-token", "key": "mock-client-key"}
ADMIN = {"X-Mock-Admin-Token": "mock-admin-token"}


def _settings(base_url: str = "https://boond.example/api", **over: Any) -> Settings:
    values: dict[str, Any] = {
        "base_url": base_url,
        "client_token": SECRETS["client"],
        "client_key": SECRETS["key"],
        "validator_resource_id": 2,
        "daily_call_limit": 1000,
    }
    values.update(over)
    return Settings(**values)


def _check(tool: str, value: dict[str, Any]) -> None:
    """The mapped answer fits the profile, when the profile helper is there."""
    try:
        schema = importlib.import_module("tests.profile_schema")
    except ImportError:
        return
    schema.validate_output(tool, value)


def _listing(key: str, page: Any) -> dict[str, Any]:
    return {key: page.items, "total": page.total, "next_cursor": page.next_cursor}


# ─────────────────────────────── the wrapper around the simulator ───────────────────────────────


class Shim(httpx.AsyncBaseTransport):
    """The simulator, plus the one route it lacks (the invoice's information), and a count of what reached it."""

    def __init__(self, mock: Any) -> None:
        self.mock = mock
        self.asgi = httpx.ASGITransport(app=mock.app)
        self.reached = 0
        self.seen: list[tuple[str, str]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.reached += 1
        self.seen.append((request.method, request.url.path))
        parts = request.url.path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "invoices"] and parts[3] == "information":
            invoice = next((i for i in self.mock.state.dataset["invoices"] if i["id"] == parts[2]), None)
            if invoice is None:
                return httpx.Response(404, json={"errors": [{"status": "404", "detail": "HTTP 404"}]})
            if request.method == "PUT":
                import json

                sent = json.loads(request.content)["data"]["attributes"]
                invoice["attributes"].update(sent)
            return httpx.Response(200, json={"data": invoice})
        return await self.asgi.handle_async_request(request)


@dataclass
class World:
    mock: Any
    shim: Shim
    counter: CallCounter
    reader: ApiReader
    writer: ApiWriter
    client: BoondClient

    def journal(self) -> list[dict[str, Any]]:
        return list(self.mock.state.writes)


@pytest.fixture
async def world() -> AsyncIterator[World]:
    mock = pytest.importorskip("boondmanager_mock")
    mock.state.reset()
    shim = Shim(mock)
    http = httpx.AsyncClient(base_url="http://boond.test/api", transport=shim)
    counter = CallCounter(1000)
    reader, writer, client = build_api_backends(_settings(), counter, http)
    yield World(mock, shim, counter, reader, writer, client)
    await http.aclose()
    mock.state.reset()


# ─────────────────────────────── authentication and the counter ───────────────────────────────


def test_the_jwt_is_the_one_the_extractor_and_the_simulator_build() -> None:
    mock = pytest.importorskip("boondmanager_mock")
    jwt = build_client_jwt("u", "c", "k")
    assert jwt == mock.build_client_jwt("u", "c", "k")
    header, payload, signature = jwt.split(".")
    assert "=" not in jwt
    import base64
    import json

    assert json.loads(base64.urlsafe_b64decode(payload + "==")) == {"userToken": "u", "clientToken": "c"}
    assert json.loads(base64.urlsafe_b64decode(header + "==")) == {"alg": "HS256", "typ": "JWT"}
    assert signature
    assert JWT_HEADER_NAME == "X-Jwt-Client-Boondmanager"


async def test_every_request_is_counted_before_it_is_sent(world: World) -> None:
    await world.reader.get_person("1")
    assert world.counter.used == world.shim.reached == 1
    await world.reader.list_orders(
        project_id=None,
        client_id=None,
        status=None,
        with_remaining_only=False,
        customer_po_reference=None,
        limit=100,
        offset=0,
    )
    assert world.counter.used == world.shim.reached
    assert world.counter.used > 1


async def test_a_spent_budget_sends_nothing(world: World) -> None:
    http = httpx.AsyncClient(base_url="http://boond.test/api", transport=world.shim)
    counter = CallCounter(2)
    reader, _, _ = build_api_backends(_settings(daily_call_limit=2), counter, http)
    await reader.get_person("1")
    await reader.get_person("2")
    before = world.shim.reached
    with pytest.raises(RateLimited, match="daily budget"):
        await reader.get_person("3")
    assert world.shim.reached == before
    await http.aclose()


async def test_a_spent_budget_stops_a_write_before_it_leaves(world: World) -> None:
    http = httpx.AsyncClient(base_url="http://boond.test/api", transport=world.shim)
    _, writer, _ = build_api_backends(_settings(), CallCounter(1), http)
    with pytest.raises(RateLimited):
        await writer.decide_expense_line("1:1", "validated", None)
    assert world.shim.reached == 0 or world.journal() == []
    await http.aclose()


async def test_a_429_of_the_system_is_rate_limited_and_not_retried(world: World) -> None:
    rule = {"kind": "rate_limit", "scope": "/api/resources/*", "after_requests": 0, "retry_after_seconds": 5}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=world.mock.app), base_url="http://m") as admin:
        assert (await admin.post("/__admin/inject", headers=ADMIN, json=rule)).status_code == 200
    before = world.shim.reached
    with pytest.raises(RateLimited, match="429"):
        await world.reader.get_person("1")
    assert world.shim.reached == before + 1  # one request, no retry


async def test_wrong_credentials_are_a_backend_error_that_names_no_token(world: World) -> None:
    http = httpx.AsyncClient(base_url="http://boond.test/api", transport=world.shim)
    bad = _settings(client_key="the-wrong-key-xyz")
    reader, _, _ = build_api_backends(bad, CallCounter(10), http)
    with acting_with(SecretStr("secret-user-abc")), pytest.raises(BackendError) as caught:
        await reader.get_person("1")
    message = str(caught.value)
    for leaked in ("the-wrong-key-xyz", "secret-user-abc", "mock-client-token", "eyJ"):
        assert leaked not in message
    assert "422" in message
    await http.aclose()


# ─────────────────────────────── reads ───────────────────────────────


async def test_people(world: World) -> None:
    page = await world.reader.list_people(name=None, email=None, status=None, kind=None, limit=100, offset=0)
    _check("list_people", _listing("people", page))
    assert page.total == len(world.mock.state.dataset["resources"])
    assert {p["kind"] for p in page.items} <= {"employee", "freelance"}
    one = page.items[0]
    found = await world.reader.list_people(
        name=one["name"].upper(), email=None, status=None, kind=None, limit=5, offset=0
    )
    assert one["id"] in {p["id"] for p in found.items}
    person = await world.reader.get_person(one["id"])
    assert person["name"] == one["name"]
    _check("get_person", {"person": person})
    with pytest.raises(NotFound):
        await world.reader.get_person("99999999")


async def test_paging_walks_every_row_once(world: World) -> None:
    seen: list[str] = []
    offset = 0
    while True:
        page = await world.reader.list_people(name=None, email=None, status=None, kind=None, limit=10, offset=offset)
        seen += [p["id"] for p in page.items]
        if page.next_cursor is None:
            break
        offset += 10
    assert len(seen) == len(set(seen)) == page.total


async def test_projects_and_their_client(world: World) -> None:
    page = await world.reader.list_projects(client_id=None, status=None, person_id=None, name=None, limit=100, offset=0)
    _check("list_projects", _listing("projects", page))
    assert page.total == 12
    assert all(p["client_name"] and p["client_id"] for p in page.items)
    one = await world.reader.get_project(page.items[0]["id"])
    assert one == page.items[0] or one["id"] == page.items[0]["id"]
    with pytest.raises(NotFound):
        await world.reader.get_project("99999999")
    with pytest.raises(NotSupported, match="person"):
        await world.reader.list_projects(client_id=None, status=None, person_id="1", name=None, limit=10, offset=0)


async def test_orders_remaining_is_the_servers_arithmetic(world: World) -> None:
    page = await world.reader.list_orders(
        project_id=None,
        client_id=None,
        status=None,
        with_remaining_only=False,
        customer_po_reference=None,
        limit=100,
        offset=0,
    )
    _check("list_orders", _listing("orders", page))
    order = page.items[0]
    assert order["id"] == "1" and order["status"] == "active" and order["currency"] == "EUR"
    assert order["remaining_amount"] == "251888.00"  # 561000.00 - 309112.00
    assert (await world.reader.get_order("1"))["remaining_amount"] == "251888.00"
    exact = await world.reader.list_orders(
        project_id=None,
        client_id=None,
        status=None,
        with_remaining_only=True,
        customer_po_reference="PO-68767",
        limit=100,
        offset=0,
    )
    assert [o["id"] for o in exact.items] == ["1"]
    with pytest.raises(NotFound):
        await world.reader.get_order("99999999")


async def test_timesheets_of_a_month_and_one_with_its_lines(world: World) -> None:
    page = await world.reader.list_timesheets(
        month="2026-05", person_id=None, project_id=None, state=None, limit=100, offset=0
    )
    _check("list_timesheets", _listing("timesheets", page))
    assert page.total > 0 and {t["month"] for t in page.items} == {"2026-05"}
    validated = await world.reader.list_timesheets(
        month="2026-05", person_id=None, project_id=None, state="validated", limit=100, offset=0
    )
    assert all(t["state"] == "validated" for t in validated.items)
    worked = next(t for t in page.items if t["days_worked"] != "0")
    sheet = await world.reader.get_timesheet(worked["id"])
    _check("get_timesheet", {"timesheet": sheet})
    assert sheet["lines"] and sheet["days_worked"] == worked["days_worked"]
    only = await world.reader.list_timesheets(
        month="2026-05", person_id=worked["person"]["id"], project_id=None, state=None, limit=100, offset=0
    )
    assert worked["id"] in {t["id"] for t in only.items} and all(
        t["person"]["id"] == worked["person"]["id"] for t in only.items
    )
    with pytest.raises(NotFound):
        await world.reader.get_timesheet("99999999")


async def test_deliveries_are_not_supported_and_cost_nothing(world: World) -> None:
    with pytest.raises(NotSupported, match="missions"):
        await world.reader.list_deliveries(
            order_id=None, project_id=None, state=None, delivered_from=None, delivered_to=None, limit=10, offset=0
        )
    assert world.shim.reached == 0


async def test_invoices(world: World) -> None:
    page = await world.reader.list_invoices(
        client_id=None, order_id=None, project_id=None, period=None, state=None, number=None, limit=100, offset=0
    )
    _check("list_invoices", _listing("invoices", page))
    assert page.total == 58
    first = page.items[0]
    exact = await world.reader.list_invoices(
        client_id=None,
        order_id=None,
        project_id=None,
        period=None,
        state=None,
        number=first["number"],
        limit=5,
        offset=0,
    )
    assert [i["id"] for i in exact.items] == [first["id"]]
    paid = await world.reader.list_invoices(
        client_id=None,
        order_id=first["order_id"],
        project_id=None,
        period=None,
        state="paid",
        number=None,
        limit=100,
        offset=0,
    )
    assert paid.items and all(i["state"] == "paid" and i["order_id"] == first["order_id"] for i in paid.items)
    invoice = await world.reader.get_invoice(first["id"])
    _check("get_invoice", {"invoice": invoice})
    assert invoice["total_excl_tax"] == first["total_excl_tax"]
    assert "bank" not in str(invoice).lower() and "iban" not in str(invoice).lower()
    with pytest.raises(NotFound):
        await world.reader.get_invoice("99999999")


async def test_absences(world: World) -> None:
    page = await world.reader.list_absences(
        person_id=None, email=None, start=None, end=None, kind=None, state=None, limit=100, offset=0
    )
    _check("list_absences", _listing("absences", page))
    assert page.total == 54
    inside = await world.reader.list_absences(
        person_id=None,
        email=None,
        start=date(2026, 8, 1),
        end=date(2026, 8, 31),
        kind=None,
        state=None,
        limit=100,
        offset=0,
    )
    # An absence OVERLAPPING the range counts (the HR profile's reading), not only one that starts inside it.
    assert inside.items and all(a["start_date"] <= "2026-08-31" and a["end_date"] >= "2026-08-01" for a in inside.items)
    assert all(a["person"].get("email") for a in page.items)  # the work e-mail, the join key of the HR profile


async def test_the_hr_reads_on_the_simulator_cost_one_call_per_person_and_return_no_pay(world: World) -> None:
    people = (await world.reader.list_people(name=None, email=None, status=None, kind=None, limit=100, offset=0)).total
    pay = await world.reader.list_pay_variables(period="2026-03", person_id=None, kind=None, limit=100, offset=0)
    _check("list_pay_variables", _listing("variables", pay))
    assert pay.total > 0 and all(v["state"] == "draft" and v["period"] == "2026-03" for v in pay.items)
    assert all(v["amount"] and v["currency"] == "EUR" for v in pay.items)
    spent = world.shim.reached
    assert spent == 1 + 1 + people  # the people listing above, the walk, one `/advantages` each
    await world.reader.list_pay_variables(period="2026-03", person_id=None, kind="allowance", limit=100, offset=0)
    assert world.shim.reached == spent  # the same scan, held
    moves = await world.reader.list_movements(kind=None, start=None, end=None, person_id=None, limit=100, offset=0)
    _check("list_movements", _listing("movements", moves))
    assert {m["kind"] for m in moves.items} == {"arrival", "departure"}
    mine = await world.reader.list_movements(kind=None, start=None, end=None, person_id="4", limit=100, offset=0)
    assert mine.total == 1 and mine.items[0]["effective_date"] == "2016-03-15"
    assert {method for method, _ in world.shim.seen} == {"GET"}
    text = (str(pay.items) + str(moves.items)).lower()
    for private in ("salary", "9800", "991.24", "classification", "syntec", "dateofbirth", "healthcare"):
        assert private not in text


async def test_expense_lines_and_their_receipts(world: World) -> None:
    page = await world.reader.list_expense_lines(
        person_id=None,
        report_id=None,
        project_id=None,
        state=None,
        start=None,
        end=None,
        rebillable=None,
        limit=100,
        offset=0,
    )
    _check("list_expense_lines", _listing("expense_lines", page))
    assert page.total == 60
    assert all(":" in line["id"] and line["has_receipt"] is False for line in page.items)
    waiting = await world.reader.list_expense_lines(
        person_id=None,
        report_id=None,
        project_id=None,
        state="submitted",
        start=None,
        end=None,
        rebillable=None,
        limit=100,
        offset=0,
    )
    assert waiting.total == 14


async def test_a_receipt_is_a_file_on_the_report(world: World) -> None:
    for line in world.mock.state.dataset["expenses"]:
        line["attributes"]["has_attachment"] = True  # a tenant that exposes it on the row
    page = await world.reader.list_expense_lines(
        person_id=None,
        report_id=None,
        project_id=None,
        state=None,
        start=None,
        end=None,
        rebillable=None,
        limit=5,
        offset=0,
    )
    assert all(line["has_receipt"] for line in page.items)


# ─────────────────────────────── writes ───────────────────────────────


def _new(order: str = "1", unit_price: str = "650.00", quantity: str = "2") -> NewInvoice:
    amount = f"{float(unit_price) * float(quantity):.2f}"
    return NewInvoice(
        order_id=order,
        period="2026-11",
        reference="REF-NOV",
        note="Prepared by the agent",
        lines=[InvoiceLine("Consulting, November 2026", quantity, "day", unit_price, amount, timesheet_id="TS-9")],
    )


async def test_a_draft_is_created_marked_and_found_again(world: World) -> None:
    draft = await world.writer.create_invoice_draft(_new(), action_key="ak-1")
    _check("create_invoice_draft", {"invoice_id": draft["id"], "created": True, "invoice": draft})
    assert draft["state"] == "draft" and draft["total_excl_tax"] == "1300.00" and "number" not in draft
    assert draft["lines"][0]["description"].endswith("[timesheet TS-9]")
    posted = [w for w in world.journal() if w["action"] == "create_invoice"]
    assert len(posted) == 1
    sent = posted[0]["body"]["data"]
    assert posted[0]["params"] == {"method": "legacy"}
    assert sent["attributes"]["startDate"] == "2026-11-01" and sent["attributes"]["endDate"] == "2026-11-30"
    assert sent["attributes"]["buyerReference"] == "REF-NOV"
    assert sent["relationships"]["order"]["data"] == {"id": "1", "type": "order"}
    record = sent["attributes"]["invoiceRecords"][0]
    assert (record["amountExcludingTax"], record["quantity"]) == (650.0, 2.0)
    stored = world.mock.state.dataset["invoices"][-1]["attributes"]["informationComments"]
    assert stored == "tranibor-action:ak-1\nPrepared by the agent"
    # the natural key and the marker
    assert [d["id"] for d in await world.writer.drafts_of("1", "2026-11")] == [draft["id"]]
    assert await world.writer.drafts_of("1", "2026-12") == []
    again = await world.writer.draft_of_action("1", "ak-1")
    assert again is not None and again["id"] == draft["id"]
    assert await world.writer.draft_of_action("1", "ak-other") is None


async def test_a_draft_above_the_ordered_turnover_is_the_vendors_4324(world: World) -> None:
    with pytest.raises(BackendError, match="4324"):
        await world.writer.create_invoice_draft(_new(unit_price="9000000.00", quantity="1"), action_key="ak-2")
    assert [w for w in world.journal() if w["action"] == "create_invoice"] == []


async def test_a_closed_order_is_a_conflict_and_nothing_is_posted(world: World) -> None:
    world.mock.state.dataset["orders"][0]["attributes"]["state"] = 0  # archived: the measured code of a closed order
    with pytest.raises(Conflict, match="order_closed"):
        await world.writer.create_invoice_draft(_new(), action_key="ak-3")
    assert world.journal() == []
    with pytest.raises(NotFound):
        await world.writer.create_invoice_draft(_new(order="99999999"), action_key="ak-3")


async def test_a_draft_is_discarded_and_an_issued_invoice_is_not(world: World) -> None:
    draft = await world.writer.create_invoice_draft(_new(), action_key="ak-4")
    done = await world.writer.discard_invoice_draft(draft["id"], "Creation undone.")
    assert done == {"invoice_id": draft["id"], "state": "cancelled", "previous_state": "draft", "discarded": True}
    assert [w["action"] for w in world.journal()] == ["create_invoice", "delete_invoice"]
    with pytest.raises(NotFound):
        await world.writer.discard_invoice_draft(draft["id"], None)
    with pytest.raises(Conflict, match="not_a_draft"):
        await world.writer.discard_invoice_draft("1", None)  # paid
    assert [w["action"] for w in world.journal()] == ["create_invoice", "delete_invoice"]


def _reports() -> dict[str, list[dict[str, Any]]]:
    import boondmanager_mock as mock

    grouped: dict[str, list[dict[str, Any]]] = {}
    for line in mock.state.dataset["expenses"]:
        grouped.setdefault(line["attributes"]["expensesReport"]["id"], []).append(line)
    return grouped


def _single_line_report(world: World, wanted: str) -> str:
    """Make a one-line report in the wanted state (the simulator's own reports hold several lines)."""
    lines = world.mock.state.dataset["expenses"]
    victim = lines[0]
    victim["attributes"]["expensesReport"] = {**victim["attributes"]["expensesReport"], "id": "9001", "state": wanted}
    return f"9001:{victim['id']}"


async def test_validate_reject_and_reopen_decide_the_report_of_a_single_line(world: World) -> None:
    line = _single_line_report(world, "waitingForValidation")
    ok = await world.writer.decide_expense_line(line, "validated", "fine")
    assert ok == {"expense_line_id": line, "state": "validated", "previous_state": "submitted", "changed": True}
    again = await world.writer.decide_expense_line(line, "validated", None)
    assert (again["changed"], again["state"]) == (False, "validated")
    back = await world.writer.decide_expense_line(line, "submitted", "Validation undone.")
    assert (back["state"], back["previous_state"], back["changed"]) == ("submitted", "validated", True)
    nothing = await world.writer.decide_expense_line(line, "submitted", None)
    assert nothing["changed"] is False
    rejected = await world.writer.decide_expense_line(line, "rejected", "No receipt")
    assert (rejected["state"], rejected["changed"]) == ("rejected", True)
    assert (await world.writer.decide_expense_line(line, "rejected", "again"))["changed"] is False
    steps = [(w["action"], w["to"], w.get("reason")) for w in world.journal()]
    assert steps == [
        ("validate", "validated", None),
        ("unvalidate", "waitingForValidation", None),
        ("reject", "rejected", "No receipt"),
    ]
    assert {w["validator"] for w in world.journal()} == {"2"}
    for result in (ok, back, rejected):
        _check("validate_expense_line", result)


async def test_decisions_the_system_has_no_route_for(world: World) -> None:
    line = _single_line_report(world, "rejected")
    with pytest.raises(NotSupported, match="no route to reopen"):
        await world.writer.decide_expense_line(line, "submitted", None)
    with pytest.raises(Conflict, match="not_submitted"):
        await world.writer.decide_expense_line(line, "validated", None)
    assert world.journal() == []
    draft = _single_line_report(world, "savedAndNoValidation")
    with pytest.raises(Conflict, match="not_submitted"):
        await world.writer.decide_expense_line(draft, "rejected", "x")
    assert world.journal() == []


async def test_a_report_of_several_lines_is_not_decided_through_one_of_them(world: World) -> None:
    grouped = _reports()
    report, lines = next(
        (r, ls)
        for r, ls in grouped.items()
        if len(ls) > 1 and ls[0]["attributes"]["expensesReport"]["state"] == "waitingForValidation"
    )
    with pytest.raises(NotSupported, match=f"report {report} holds {len(lines)} lines"):
        await world.writer.decide_expense_line(f"{report}:{lines[0]['id']}", "validated", None)
    assert world.journal() == []
    assert all(line["attributes"]["expensesReport"]["state"] == "waitingForValidation" for line in lines)


async def test_unknown_lines_and_reports(world: World) -> None:
    with pytest.raises(NotFound):
        await world.writer.decide_expense_line("99999:1", "validated", None)
    with pytest.raises(NotFound):
        await world.writer.decide_expense_line("1:99999", "validated", None)
    with pytest.raises(NotFound):
        await world.writer.decide_expense_line("garbage", "validated", None)


# ─────────────────────────────── respx: what the simulator cannot serve ───────────────────────────────

BASE = "https://boond.example/api"


@pytest.fixture
async def stub() -> AsyncIterator[tuple[respx.MockRouter, ApiReader, ApiWriter, CallCounter]]:
    counter = CallCounter(1000)
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        reader, writer, client = build_api_backends(_settings(), counter)
        yield router, reader, writer, counter
        await client.aclose()


def _order_json(state: int = 1) -> dict[str, Any]:
    return {"data": {"id": "7", "type": "order", "attributes": {"state": state}, "relationships": {}}}


async def test_the_request_carries_the_jwt_and_follows_no_redirect(stub: Any) -> None:
    router, reader, _, _ = stub
    route = router.get("/resources/1").respond(302, headers={"Location": "https://elsewhere.example/"})
    with pytest.raises(BackendError, match="302"):
        await reader.get_person("1")
    assert route.call_count == 1
    assert route.calls[0].request.headers[JWT_HEADER_NAME] == build_client_jwt(*SECRETS.values())
    assert not any(c.request.url.host == "elsewhere.example" for c in router.calls)


@pytest.mark.parametrize("target", ["validated", "rejected", "submitted"])
async def test_without_a_validator_an_expense_decision_is_refused_before_any_call(stub: Any, target: Any) -> None:
    router, _, writer, counter = stub
    writer.validator = None
    with pytest.raises(NotSupported, match="validator_resource_id"):
        await writer.decide_expense_line("9:1", target, "why")
    assert not router.calls and counter.used == 0


async def test_a_failure_is_not_retried(stub: Any) -> None:
    router, reader, _, counter = stub
    route = router.get("/resources/1").respond(
        503, json={"errors": [{"status": "503", "detail": "HTTP 503 (GET /api)"}]}
    )
    with pytest.raises(BackendError, match=r"503.*HTTP 503"):
        await reader.get_person("1")
    assert route.call_count == 1 and counter.used == 1


async def test_a_timeout_and_a_dropped_connection_are_backend_errors(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/resources/1").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(BackendError, match="in time"):
        await reader.get_person("1")
    router.get("/resources/2").mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(BackendError, match="could not be reached"):
        await reader.get_person("2")


async def test_a_422_names_the_vendors_detail(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/times-reports").respond(
        422, json={"errors": [{"status": "422", "code": "1017", "detail": "1017 - Missing required attribute"}]}
    )
    router.get("/times").respond(200, json={"data": [], "meta": {"totals": {"rows": 0}}})
    with pytest.raises(BackendError, match="1017 - Missing required attribute"):
        await reader.list_timesheets(month="2026-05", person_id=None, project_id=None, state=None, limit=10, offset=0)


async def test_the_information_marker_is_written_with_the_put_the_raml_describes(stub: Any) -> None:
    router, _, writer, _ = stub
    router.get("/orders/7").respond(200, json=_order_json())
    post = router.post("/invoices").respond(200, json={"data": {"id": "55", "type": "invoice"}})
    put = router.put("/invoices/55/information").respond(200, json={"data": {"id": "55", "type": "invoice"}})
    router.get("/invoices/55").respond(
        200,
        json={
            "data": {
                "id": "55",
                "type": "invoice",
                "attributes": {
                    "state": 0,
                    "currency": 0,
                    "turnoverInvoicedExcludingTax": 1300.0,
                    "turnoverInvoicedIncludingTax": 1560.0,
                    "startDate": "2026-11-01",
                    "bankDetailIban": "FR7630006000011234567890189",
                    "invoiceRecords": [{"description": "Consulting", "quantity": 2, "amountExcludingTax": 650}],
                },
                "relationships": {"order": {"data": {"id": "7", "type": "order"}}},
            }
        },
    )
    router.get("/orders/7").respond(200, json=_order_json())
    draft = await writer.create_invoice_draft(_new(order="7"), action_key="ak-9")
    import json

    assert json.loads(put.calls[0].request.content) == {
        "data": {
            "type": "invoice",
            "attributes": {"informationComments": "tranibor-action:ak-9\nPrepared by the agent"},
        }
    }
    assert post.calls[0].request.url.params["method"] == "legacy"
    assert draft["lines"] == [
        {"description": "Consulting", "quantity": "2", "unit_price": "650.00", "amount": "1300.00"}
    ]
    assert "FR76" not in str(draft) and "bank" not in str(draft).lower()


async def test_a_draft_whose_marker_cannot_be_written_is_taken_back(stub: Any) -> None:
    router, _, writer, _ = stub
    router.get("/orders/7").respond(200, json=_order_json())
    router.post("/invoices").respond(200, json={"data": {"id": "56", "type": "invoice"}})
    router.put("/invoices/56/information").respond(405, json={"errors": [{"status": "405", "detail": "HTTP 405"}]})
    delete = router.delete("/invoices/56").respond(200, json={})
    with pytest.raises(BackendError, match="405"):
        await writer.create_invoice_draft(_new(order="7"), action_key="ak-10")
    assert delete.call_count == 1


async def test_a_draft_without_a_marker_endpoint_is_not_one_of_ours(stub: Any) -> None:
    router, _, writer, _ = stub
    router.get("/invoices").respond(
        200,
        json={
            "data": [
                {
                    "id": "60",
                    "type": "invoice",
                    "attributes": {"state": 0, "startDate": "2026-11-01"},
                    "relationships": {"order": {"data": {"id": "7", "type": "order"}}},
                }
            ],
            "meta": {"totals": {"rows": 1}},
        },
    )
    router.get("/invoices/60").respond(404, json={"errors": [{"status": "404", "detail": "HTTP 404"}]})
    router.get("/invoices/60/information").respond(404, json={})
    with pytest.raises(NotFound):
        await writer.draft_of_action("7", "ak-1")  # the draft vanished between the two reads: nothing is guessed


# ─────────────────────────────── a member's rights: what they may not see ───────────────────────────────


FORBIDDEN = {"errors": [{"status": "403", "detail": "HTTP 403"}]}


def _row(kind: str, identifier: str, related: dict[str, str] | None = None, **attributes: Any) -> dict[str, Any]:
    names = {"mainManager": "resource"}
    return {
        "id": identifier,
        "type": kind,
        "attributes": attributes,
        "relationships": {
            name: {"data": {"id": ref, "type": names.get(name, name)}} for name, ref in (related or {}).items()
        },
    }


def _collection(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"data": list(rows), "meta": {"totals": {"rows": len(rows)}}}


async def test_hidden_managers_and_clients_are_labels_and_cost_no_call_in_a_listing(stub: Any) -> None:
    """Twenty projects whose manager and client the member may not see: the projects are the answer, by id, and the
    listing costs the pages of its collections, not one call per hidden person (the day's limit is shared)."""
    router, reader, _, counter = stub
    router.get("/projects").respond(
        200,
        json=_collection(
            *(
                _row("project", str(n), {"mainManager": str(900 + n), "company": str(700 + n)}, title=f"P{n:02d}")
                for n in range(1, 21)
            )
        ),
    )
    router.get("/companies").respond(200, json=_collection(_row("company", "701", name="Client A")))
    router.get("/resources").respond(200, json=_collection(_row("resource", "901", firstName="Ana", lastName="Lo")))
    hidden = router.get(url__regex=r".*/(resources|companies)/\d+$").respond(403, json=FORBIDDEN)
    page = await reader.list_projects(client_id=None, status=None, person_id=None, name=None, limit=50, offset=0)
    assert page.total == 20
    assert page.items[0]["client_name"] == "Client A" and "Ana" in page.items[0]["manager"]["name"]
    assert page.items[1]["manager"] == {"id": "902", "name": "902"}
    assert page.items[1]["client_id"] == "702" and "client_name" not in page.items[1]
    assert not hidden.called and counter.used == 3


async def test_one_project_whose_manager_and_client_are_hidden_is_still_read(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/projects").respond(
        200, json=_collection(_row("project", "4", {"mainManager": "27", "company": "8"}, title="Migration"))
    )
    router.get("/resources/27").respond(403, json=FORBIDDEN)
    router.get("/companies/8").respond(403, json=FORBIDDEN)
    project = await reader.get_project("4")
    assert project["name"] == "Migration" and project["client_id"] == "8" and "client_name" not in project
    assert project["manager"] == {"id": "27", "name": "27"}


async def test_a_refused_token_is_never_read_as_a_hidden_label(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/projects").respond(200, json=_collection(_row("project", "4", {"mainManager": "27"}, title="M")))
    router.get("/resources/27").respond(401, json={})
    with pytest.raises(BackendError, match="401"):
        await reader.get_project("4")


async def test_a_hidden_order_is_an_error_not_an_invoice_without_a_client(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/invoices/60").respond(
        200, json={"data": _row("invoice", "60", {"order": "7"}, state=0, startDate="2026-11-01")}
    )
    router.get("/orders/7").respond(403, json=FORBIDDEN)
    with pytest.raises(BackendError, match=r"403.*GET /orders/7"):
        await reader.get_invoice("60")


async def test_a_collection_the_member_may_not_read_costs_one_call(stub: Any) -> None:
    router, reader, _, counter = stub
    router.get("/orders").respond(403, json=FORBIDDEN)
    with pytest.raises(BackendError, match=r"403.*GET /orders"):
        await reader.list_orders(
            project_id=None, client_id=None, status=None, with_remaining_only=False, customer_po_reference=None,
            limit=1, offset=0,
        )  # fmt: skip
    assert counter.used == 1
    router.get("/projects").respond(403, json=FORBIDDEN)
    with pytest.raises(BackendError, match=r"403.*GET /projects"):
        await reader.list_projects(client_id=None, status=None, person_id=None, name=None, limit=1, offset=0)
    assert counter.used == 2


# ─────────────────── narrowed by BoondManager: references in `keywords` and `states[]` ───────────────────


def _sent(route: Any) -> list[tuple[str, str]]:
    return list(route.calls[0].request.url.params.multi_items())


async def test_invoices_of_a_client_are_narrowed_by_boondmanager_and_checked_again(stub: Any) -> None:
    """`keywords=CSOC<client>` and `states[]` do the work (measured 2026-12-18); a row BoondManager lets through
    anyway (a filter it dropped) is filtered here; the few related rows are read by id, no collection is walked."""
    router, reader, _, counter = stub
    invoices = router.get("/invoices").respond(
        200,
        json=_collection(
            _row("invoice", "60", {"order": "7"}, state=3, startDate="2026-10-01"),
            _row("invoice", "61", {"order": "8"}, state=3, startDate="2026-10-01"),  # another client's
            _row("invoice", "62", {"order": "7"}, state=2, startDate="2026-11-01"),  # unpaid: not `paid`
        ),
    )
    router.get("/orders/7").respond(200, json={"data": _row("order", "7", {"project": "4"}, state=1)})
    router.get("/orders/8").respond(200, json={"data": _row("order", "8", {"project": "9"}, state=1)})
    router.get("/projects/4").respond(200, json={"data": _row("project", "4", {"company": "5"}, title="P")})
    router.get("/projects/9").respond(200, json={"data": _row("project", "9", {"company": "6"}, title="Q")})
    router.get("/companies/5").respond(200, json={"data": _row("company", "5", name="Client A")})
    router.get("/companies/6").respond(200, json={"data": _row("company", "6", name="Client B")})
    walked = router.get(url__regex=r".*/(orders|projects|companies)$").respond(500)
    page = await reader.list_invoices(
        client_id="5", order_id=None, project_id=None, period=None, state="paid", number=None, limit=10, offset=0
    )
    assert [i["id"] for i in page.items] == ["60"] and page.items[0]["client_name"] == "Client A"
    sent = _sent(invoices)
    assert ("keywords", "CSOC5") in sent and ("states[]", "3") in sent
    assert not walked.called and counter.used == 7


async def test_references_are_anded_and_a_period_keeps_its_window(stub: Any) -> None:
    router, reader, _, _ = stub
    invoices = router.get("/invoices").respond(200, json=_collection())
    await reader.list_invoices(
        client_id="5", order_id="7", project_id="4", period="2026-11", state=None, number=None, limit=10, offset=0
    )
    sent = dict(_sent(invoices))
    assert sorted(sent["keywords"].split()) == ["BDC7", "CSOC5", "PRJ4"]
    assert (sent["period"], sent["startDate"], sent["endDate"]) == ("period", "2026-11-01", "2026-11-30")
    assert "states[]" not in sent


async def test_orders_of_a_project_and_a_status_no_code_means(stub: Any) -> None:
    router, reader, _, counter = stub
    orders = router.get("/orders").respond(
        200, json=_collection(_row("order", "7", {"project": "4"}, state=1, turnoverOrderedExcludingTax=10))
    )
    router.get("/projects/4").respond(200, json={"data": _row("project", "4", {"company": "5"}, title="P")})
    router.get("/companies/5").respond(200, json={"data": _row("company", "5", name="Client A")})
    page = await reader.list_orders(
        project_id="4", client_id=None, status="active", with_remaining_only=False, customer_po_reference=None,
        limit=10, offset=0,
    )  # fmt: skip
    assert [o["id"] for o in page.items] == ["7"] and page.items[0]["status"] == "active"
    assert ("keywords", "PRJ4") in _sent(orders) and ("states[]", "1") in _sent(orders)
    used = counter.used
    # No order state of this tenant means `draft`: nothing is asked.
    none = await reader.list_orders(
        project_id=None, client_id=None, status="draft", with_remaining_only=False, customer_po_reference=None,
        limit=10, offset=0,
    )  # fmt: skip
    assert none.total == 0 and counter.used == used


async def test_the_drafts_of_an_order_are_one_narrowed_read(stub: Any) -> None:
    router, _, writer, counter = stub
    invoices = router.get("/invoices").respond(
        200, json=_collection(_row("invoice", "61", {"order": "7"}, state=1, startDate="2026-11-01"))
    )
    assert await writer.drafts_of("7", None) == []  # an issued row BoondManager let through is not a draft
    sent = _sent(invoices)
    assert ("keywords", "BDC7") in sent and ("states[]", "0") in sent and counter.used == 1


@pytest.mark.parametrize(
    ("code", "state"),
    [(0, "draft"), (1, "issued"), (2, "issued"), (3, "paid"), (4, "issued"), (6, "cancelled"), (10, "draft")],
)
async def test_the_measured_invoice_state_codes(stub: Any, code: int, state: str) -> None:
    router, reader, _, _ = stub
    router.get("/invoices/60").respond(
        200, json={"data": _row("invoice", "60", {"order": "7"}, state=code, startDate="2026-11-01")}
    )
    router.get("/orders/7").respond(200, json={"data": _row("order", "7", {"project": "4"}, state=0)})
    router.get("/projects/4").respond(200, json={"data": _row("project", "4", {"company": "5"}, title="P")})
    router.get("/companies/5").respond(200, json={"data": _row("company", "5", name="Client A")})
    assert (await reader.get_invoice("60"))["state"] == state
    assert (await reader.get_order("7"))["status"] == "closed"  # 0 is an archived order


async def test_a_pro_forma_is_listed_as_a_draft_and_never_discarded(stub: Any) -> None:
    router, _, writer, _ = stub
    router.get("/invoices/60").respond(200, json={"data": _row("invoice", "60", {"order": "7"}, state=10)})
    deleted = router.delete("/invoices/60").respond(204)
    with pytest.raises(Conflict, match=r"not_a_draft.*state code 10"):
        await writer.discard_invoice_draft("60", None)
    assert not deleted.called


async def test_an_unknown_state_code_names_the_setting_that_maps_it(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/invoices/60").respond(200, json={"data": _row("invoice", "60", {"order": "7"}, state=5)})
    router.get("/orders/7").respond(200, json={"data": _row("order", "7", {}, state=1)})
    with pytest.raises(NotSupported, match="invoice_states"):
        await reader.get_invoice("60")


async def test_a_tenant_maps_its_own_state_codes() -> None:
    counter = CallCounter(1000)
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        reader, _, client = build_api_backends(
            _settings(invoice_states={0: "draft", 5: "paid"}, order_states={2: "active"}), counter
        )
        router.get("/invoices/60").respond(200, json={"data": _row("invoice", "60", {"order": "7"}, state=5)})
        router.get("/orders/7").respond(200, json={"data": _row("order", "7", {}, state=2)})
        invoice = await reader.get_invoice("60")
        await client.aclose()
    assert invoice["state"] == "paid"


async def test_an_invoice_in_dollars_is_listed_in_dollars(stub: Any) -> None:
    """A production tenant bills in USD too (measured 2026-12-18): one such invoice failed the whole listing."""
    router, reader, _, _ = stub
    router.get("/invoices/60").respond(
        200, json={"data": _row("invoice", "60", {"order": "7"}, state=1, currency=1, startDate="2026-11-01")}
    )
    router.get("/orders/7").respond(200, json={"data": _row("order", "7", {}, state=1)})
    assert (await reader.get_invoice("60"))["currency"] == "USD"


async def test_a_project_is_read_from_its_search_row_which_carries_the_end_date(stub: Any) -> None:
    """BoondManager's detail `/projects/{id}` has no `endDate` (measured 2026-12-18): read there, a project over
    since 2019 was `active` while its listing said `closed`."""
    router, reader, _, counter = stub
    search = router.get("/projects").respond(
        200,
        json=_collection(_row("project", "3", {}, reference="PRJ-OLD", startDate="2019-03-04", endDate="2019-09-09")),
    )
    detail = router.get("/projects/3").respond(200, json={"data": _row("project", "3", {}, reference="PRJ-OLD")})
    project = await reader.get_project("3")
    assert project["status"] == "closed" and project["end_date"] == "2019-09-09"
    assert ("keywords", "PRJ3") in _sent(search) and not detail.called and counter.used == 1


async def test_a_project_the_search_does_not_hold_is_asked_by_its_detail(stub: Any) -> None:
    router, reader, _, _ = stub
    router.get("/projects").respond(200, json=_collection())
    router.get("/projects/99").respond(404, json={"errors": [{"status": "404"}]})
    with pytest.raises(NotFound):
        await reader.get_project("99")


# ─────────────────────────────── expenses/expenses@1 on the simulator ───────────────────────────────


def _simulator_has_expense_lines() -> bool:
    try:
        import boondmanager_mock as mock
    except ImportError:
        return True  # the `world` fixture skips
    major, minor = (int(part) for part in str(mock.__version__).split(".")[:2])
    return (major, minor) >= (0, 14)


needs_expense_lines = pytest.mark.skipif(
    not _simulator_has_expense_lines(), reason="boondmanager-mock before 0.14.0 has no expenses report lines"
)


@needs_expense_lines
async def test_card_expenses_go_into_a_new_report_once(world: World) -> None:
    """Person 7 has no report for 2026-08: one is created, the lines added; proposed again, nothing is written."""
    from tranibor_boondmanager.engines.base import Composite
    from tranibor_boondmanager.tools import TimeBillingTools

    tools = TimeBillingTools(Composite(reader=world.reader, writer=world.writer, provider={"provider": "BoondManager"}))  # type: ignore[arg-type]
    types = await world.reader.expense_types("7")
    assert {"id": "4", "name": "Toll & fuel", "vat_rate": "20"} in types and all(t["id"] != "7" for t in types)
    line = {"source_id": "tx-1", "date": "2026-08-04", "expense_type_id": "4", "amount": "18.40", "title": "Toll"}
    first = await tools.record_card_expenses(
        "7", "2026-08", [line, {**line, "source_id": "tx-2", "vat_amount": "1.50"}], action_key="k1"
    )
    _check("record_card_expenses", first)
    assert first["report_created"] is True and (first["added"], first["refused"]) == (2, 0)
    again = await tools.record_card_expenses("7", "2026-08", [line], action_key="k2")
    assert [o["outcome"] for o in again["lines"]] == ["already_there"] and again["report_id"] == first["report_id"]
    assert [w["action"] for w in world.journal()] == ["create_expenses_report", "update_expenses_report"]
    report = world.mock.writes.expenses_report(first["report_id"])
    assert [x["title"] for x in report["attributes"]["actualExpenses"]] == ["[source:tx-1] Toll", "[source:tx-2] Toll"]


@needs_expense_lines
async def test_a_line_typed_by_hand_survives_the_put_with_its_receipt(world: World) -> None:
    """The simulator's PUT replaces the array: the line already there must be sent back, receipt kept."""
    from tranibor_boondmanager.engines.base import NewExpenseLine

    report = await world.writer.create_expense_report("7", "2026-09")
    hand = NewExpenseLine("hand", "2026-09-01", "1", "12.00", "Lunch")
    await world.writer.append_expense_lines(report["id"], [hand])
    (typed,) = [x for x in world.mock.state.dataset["expenses"] if x["attributes"]["title"] == "Lunch"]
    typed["attributes"]["file"] = {"id": "77", "name": "lunch.pdf"}  # the person attached a receipt
    new = NewExpenseLine("tx-9", "2026-09-02", "5", "9.99", "[source:tx-9] Parking")
    after = await world.writer.append_expense_lines(report["id"], [new])
    assert [line["title"] for line in after["lines"]] == ["Lunch", "[source:tx-9] Parking"]
    assert typed in world.mock.state.dataset["expenses"] and typed["attributes"]["file"]["id"] == "77"


@needs_expense_lines
async def test_a_submitted_report_is_not_written_and_a_second_creation_finds_the_first(world: World) -> None:
    rows = await world.client.walk("/resources/7/expenses-reports", missing_is="person")
    waiting = next(r for r in rows if r["attributes"]["state"] == "waitingForValidation")
    with pytest.raises(Conflict, match="report_submitted"):
        await world.writer.append_expense_lines(str(waiting["id"]), [])
    created = await world.writer.create_expense_report("7", "2026-10")
    assert (await world.writer.create_expense_report("7", "2026-10"))["id"] == created["id"]  # 3804, then found


# ─────────────────────────────── purchases/purchases@1 on the simulator ───────────────────────────────


def _simulator_has_payments() -> bool:
    try:
        import boondmanager_mock as mock
    except ImportError:
        return True  # the `world` fixture skips
    major, minor = (int(part) for part in str(mock.__version__).split(".")[:2])
    return (major, minor) >= (0, 15)


needs_payments = pytest.mark.skipif(
    not _simulator_has_payments(), reason="boondmanager-mock before 0.15.0 has no writable purchase payments"
)


async def _card_purchase(world: World) -> str:
    """The card's purchase of 2026 as a person creates it in BoondManager (the simulator generates its payments)."""
    body = {
        "data": {
            "type": "purchase",
            "attributes": {
                "title": "CB BOREAL XY 2026", "typeOf": 41, "state": 1, "subscription": 1, "date": "2026-01-01",
                "startDate": "2026-01-01", "endDate": "2026-12-31", "quantity": 12, "amountExcludingTax": 2000,
                "taxRate": 20, "paymentMethod": 3,
            },
            "relationships": {
                "company": {"data": {"id": "11", "type": "company"}},
                "mainManager": {"data": {"id": "2", "type": "resource"}},
                "agency": {"data": {"id": "1", "type": "agency"}},
            },
        }
    }  # fmt: skip
    return str((await world.client.request("POST", "/purchases", json_body=body))["data"]["id"])


@needs_payments
async def test_a_card_month_is_recorded_once_with_its_pdf_and_next_year_opened(world: World) -> None:
    from tranibor_boondmanager.engines.base import Composite
    from tranibor_boondmanager.engines.purchases_api import ApiPurchases
    from tranibor_boondmanager.pdf import text_of
    from tranibor_boondmanager.tools import TimeBillingTools

    composite = Composite(reader=world.reader, writer=world.writer, provider={"provider": "BoondManager"})
    tools = TimeBillingTools(composite, None, ApiPurchases(world.client))  # type: ignore[arg-type]
    tools.today = lambda: date(2026, 10, 6)  # type: ignore[method-assign]
    purchase_id = await _card_purchase(world)

    settings = await tools.get_purchase_settings()
    _check("get_purchase_settings", settings)
    assert {"id": "5", "label": "Paid - invoice to retrieve"} in settings["payment_states"]
    assert {"id": "3", "label": "Card"} in settings["payment_methods"]

    listing = await tools.list_card_purchases(2026, month="2026-09")
    _check("list_card_purchases", listing)
    (card,) = listing["purchases"]
    assert card["id"] == purchase_id and card["type"]["id"] == "41"
    (september,) = card["payments"]
    assert september["state"]["id"] == "3" and september["amount_incl_tax"] == "2400.00"

    lines = [
        {"source_id": "tx-1", "date": "2026-09-03", "label": "CB TOLL", "category": "Travel",
         "amount_excl_tax": "15.33", "vat_amount": "3.07", "amount_incl_tax": "18.40", "receipt": True},
        {"source_id": "tx-2", "date": "2026-09-12", "label": "CB HOTEL", "supplier": "Hotel du Port", "category": "",
         "amount_excl_tax": "100.00", "vat_amount": "10.00", "amount_incl_tax": "110.00", "receipt": False},
    ]  # fmt: skip
    first = await tools.record_card_month(purchase_id, "2026-09", lines, action_key="k1")
    _check("record_card_month", first)
    assert (first["outcome"], first["payment_id"], first["payment_created"]) == ("recorded", september["id"], False)
    assert first["state"]["id"] == "5" and first["amount_incl_tax"] == "128.40"
    payment = (await world.client.request("GET", f"/payments/{september['id']}"))["data"]
    attributes = payment["attributes"]
    assert (attributes["state"], attributes["number"], attributes["performedDate"]) == (5, "NA", "2026-10-06")
    assert (attributes["amountExcludingTax"], attributes["amountIncludingTax"], attributes["taxRates"]) == (
        128.4,
        128.4,
        [0.0],
    )
    assert "CB HOTEL" in attributes["informationComments"] and "[tranibor-action:" in attributes["informationComments"]
    (document,) = payment["relationships"]["files"]["data"]
    assert document["id"] == first["document_id"]
    stored = world.mock.state.documents[document["id"]]
    assert stored["attributes"]["name"] == "CB BOREAL XY--2026.09-128.40 Eur.pdf"
    assert stored["attributes"]["contentType"] == "application/pdf"
    assert text_of(stored["content"])[0] == "Relevé carte 09/2026 - CB BOREAL XY 2026"

    again = await tools.record_card_month(purchase_id, "2026-09", lines, action_key="k2")
    assert again["outcome"] == "already_there" and again["payment_id"] == september["id"]

    opened = await tools.open_card_purchase("CB BOREAL XY 2027", 2027, purchase_id, action_key="k3")
    _check("open_card_purchase", opened)
    assert opened["outcome"] == "created" and len(opened["payments"]) == 12
    assert opened["payments"][0]["month"] == "2027-01" and opened["payments"][0]["amount_excl_tax"] == "2000.00"
    assert [w["action"] for w in world.journal()] == [
        "create_purchase",
        "update_payment",
        "create_document",
        "create_purchase",
    ]


async def test_each_persons_calls_are_counted_against_their_own_share() -> None:
    counter = CallCounter(10, share=10)  # one call each
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        route = router.get("/resources/1").respond(200, json={"data": {"id": "1", "attributes": {}}})
        reader, _, client = build_api_backends(_settings(), counter)
        with acting_with(SecretStr("first-token")):
            await reader.get_person("1")
            with pytest.raises(RateLimited, match="your share"):
                await reader.get_person("1")
        with acting_with(SecretStr("second-token")):
            await reader.get_person("1")
        await client.aclose()
    assert route.call_count == 2 and counter.used == 2
