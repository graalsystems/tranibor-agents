# SPDX-License-Identifier: Apache-2.0
"""`expenses/expenses@1` on the `api` engine, against a stand-in of BoondManager's expense report routes.

The stand-in (`Reports`) serves the routes as BoondManager's public OpenAPI describes them: `GET /resources/{id}`,
`GET /agencies/{id}/activity-expenses`, `GET /resources/{id}/expenses-reports`, `POST /expenses-reports` (one report per
person and month, else 422 code 3804) and `GET` / `PUT /expenses-reports/{id}`. Its `PUT` REPLACES `actualExpenses`
with the array it is sent, which is what the server assumes and what nobody has measured: these tests prove the server
keeps every line it read when BoondManager behaves so, and says so when it does not (`replace_drops`). Nothing here
proves BoondManager itself.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.engines.api import ApiReader, ApiWriter, build_api_backends
from tranibor_boondmanager.engines.base import Composite
from tranibor_boondmanager.errors import BackendError, Conflict, NotFound
from tranibor_boondmanager.tools import TimeBillingTools

BASE = "https://boond.example/api"


def _error(status: int, code: str, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"errors": [{"status": str(status), "code": code, "detail": detail}]})


class Reports:
    """BoondManager's expense report routes, in memory. Knobs: `replace_drops` (a PUT that loses a receipt),
    `create_fails` (a POST answered 3804, as when another call created the report first)."""

    def __init__(self) -> None:
        self.reports: dict[str, dict[str, Any]] = {
            "70": {
                "id": "70",
                "type": "expensesreport",
                "attributes": {
                    "term": "2026-12",
                    "state": "savedAndNoValidation",
                    "closed": False,
                    "actualExpenses": [
                        {
                            "id": "501",
                            "startDate": "2026-12-02",
                            "number": 1,
                            "title": "Taxi",
                            "currency": 0,
                            "exchangeRate": 1,
                            "amountIncludingTax": 42.0,
                            "tax": 3.82,
                            "reinvoiced": True,
                            "isKilometricExpense": False,
                            "activityType": "production",
                            "file": "receipt-501",
                            "expenseType": {"reference": 2, "taxRate": 10, "name": "Travel"},
                            "delivery": {"data": None},
                            "batch": {"data": None},
                            "project": {"id": "12", "reference": "PRJ-12"},
                            "guestResourcesManual": ["A guest"],
                        }
                    ],
                },
                "relationships": {"resource": {"data": {"id": "7", "type": "resource"}}},
            }
        }
        self.owner = {"70": "7"}
        self.sent: list[tuple[str, str, Any]] = []
        self.replace_drops = False
        self.create_fails = False
        self._next = 900

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        body = json.loads(request.content) if request.content else None
        self.sent.append((request.method, path, body))
        parts = path.strip("/").split("/")
        if request.method == "GET" and parts == ["resources", "7"]:
            return httpx.Response(200, json={"data": {"id": "7", "type": "resource", "attributes": {},
                "relationships": {"agency": {"data": {"id": "3", "type": "agency"}}}}})  # fmt: skip
        if request.method == "GET" and parts[0] == "resources" and len(parts) == 2:
            return _error(404, "404", "HTTP 404")
        if request.method == "GET" and parts == ["agencies", "3", "activity-expenses"]:
            types = [
                {"reference": 1, "name": "Repas", "taxRate": 10, "state": True},
                {"reference": 5, "name": "Péage", "taxRate": 20.0, "state": True},
                {"reference": 8, "name": "Ancien", "taxRate": 20, "state": False},
            ]
            return httpx.Response(
                200, json={"data": {"id": "3", "type": "agency", "attributes": {"expenseTypes": types}}}
            )
        if request.method == "GET" and parts[:1] == ["resources"] and parts[2:] == ["expenses-reports"]:
            rows = [
                {"id": rid, "type": "expensesreport", "attributes": {"term": r["attributes"]["term"]}}
                for rid, r in self.reports.items()
                if self.owner[rid] == parts[1]
            ]
            return httpx.Response(200, json={"data": rows, "meta": {"totals": {"rows": len(rows)}}})
        if request.method == "POST" and parts == ["expenses-reports"]:
            term = body["data"]["attributes"]["term"]
            person = body["data"]["relationships"]["resource"]["data"]["id"]
            if self.create_fails or any(
                self.owner[rid] == person and r["attributes"]["term"] == term for rid, r in self.reports.items()
            ):
                if self.create_fails:
                    self._add(person, term)  # another call created it in between
                return _error(422, "3804", "An expenses already exists for this term and resource")
            rid = self._add(person, term)
            return httpx.Response(200, json={"data": self.reports[rid]})
        if parts[0] == "expenses-reports" and len(parts) == 2:
            report = self.reports.get(parts[1])
            if report is None:
                return _error(404, "404", "HTTP 404")
            if request.method == "PUT":
                self._replace(report, body["data"]["attributes"]["actualExpenses"])
            return httpx.Response(200, json={"data": report})
        return _error(404, "404", f"no route {request.method} {path}")

    def _add(self, person: str, term: str) -> str:
        rid = str(len(self.reports) + 80)
        self.reports[rid] = {
            "id": rid, "type": "expensesreport",
            "attributes": {"term": term, "state": "savedAndNoValidation", "closed": False, "actualExpenses": []},
        }  # fmt: skip
        self.owner[rid] = person
        return rid

    def _replace(self, report: dict[str, Any], sent: list[dict[str, Any]]) -> None:
        before = {str(i["id"]): i for i in report["attributes"]["actualExpenses"]}
        kept = []
        for item in sent:
            stored = dict(item)
            if "id" in item:
                if not self.replace_drops and before[str(item["id"])].get("file"):
                    stored["file"] = before[str(item["id"])]["file"]  # the receipt stays with its line
            else:
                self._next += 1
                stored["id"] = str(self._next)
            kept.append(stored)
        report["attributes"]["actualExpenses"] = kept


@dataclass
class World:
    boond: Reports
    reader: ApiReader
    writer: ApiWriter
    tools: TimeBillingTools
    counter: CallCounter


@pytest.fixture
async def world() -> AsyncIterator[World]:
    boond = Reports()
    http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(boond))
    counter = CallCounter(1000)
    settings = Settings(base_url=BASE, client_token="c", client_key="k", daily_call_limit=1000)  # type: ignore[arg-type]
    reader, writer, _ = build_api_backends(settings, counter, http)
    tools = TimeBillingTools(Composite(reader=reader, writer=writer, provider={"provider": "BoondManager"}))  # type: ignore[arg-type]
    yield World(boond, reader, writer, tools, counter)
    await http.aclose()


def line(source_id: str, day: str = "2026-12-04", kind: str = "5", **more: Any) -> dict[str, Any]:
    return {"source_id": source_id, "date": day, "expense_type_id": kind, "amount": "18.40", "title": "Toll", **more}


def puts(boond: Reports) -> list[Any]:
    return [body for method, _, body in boond.sent if method == "PUT"]


async def test_the_expense_types_are_the_agencys_in_use(world: World) -> None:
    assert await world.reader.expense_types("7") == [
        {"id": "1", "name": "Repas", "vat_rate": "10"},
        {"id": "5", "name": "Péage", "vat_rate": "20"},
    ]
    assert [(m, p) for m, p, _ in world.boond.sent] == [
        ("GET", "/resources/7"),
        ("GET", "/agencies/3/activity-expenses"),
    ]
    with pytest.raises(NotFound):
        await world.reader.expense_types("8")


async def test_the_report_is_sent_back_whole_with_the_new_lines_after_its_own(world: World) -> None:
    answer = await world.tools.record_card_expenses(
        "7", "2026-12", [line("tx-1", vat_amount="3.07"), line("tx-2", currency="USD")], action_key="k"
    )
    assert [(o["source_id"], o["outcome"], o["expense_line_id"]) for o in answer["lines"]] == [
        ("tx-1", "added", "70:901"),
        ("tx-2", "added", "70:902"),
    ]
    assert answer["report_id"] == "70" and answer["report_created"] is False and answer["report_state"] == "draft"
    (body,) = puts(world.boond)
    assert body["data"]["type"] == "expensesreport" and set(body["data"]["attributes"]) == {"actualExpenses"}
    kept, first, second = body["data"]["attributes"]["actualExpenses"]
    # The line the person typed, echoed: its id, its fields, its type and project by reference; no `file` (the PUT
    # schema has none), its guests as they were.
    assert kept["id"] == "501" and kept["amountIncludingTax"] == 42.0 and kept["tax"] == 3.82
    assert kept["expenseType"] == {"reference": 2} and kept["project"] == {"id": "12"}
    assert kept["delivery"] == {"data": None} and "file" not in kept and kept["guestResourcesManual"] == ["A guest"]
    assert first == {
        "startDate": "2026-12-04",
        "number": 2,
        "title": "[source:tx-1] Toll",
        "amountIncludingTax": 18.4,
        "tax": 3.07,
        "reinvoiced": False,
        "isKilometricExpense": False,
        "activityType": "internal",
        "expenseType": {"reference": 5},
        "delivery": {"data": None},
        "batch": {"data": None},
        "project": {"data": None},
    }
    assert second["number"] == 3 and second["currency"] == 1 and "tax" not in second


async def test_a_line_already_in_the_report_is_not_sent_again(world: World) -> None:
    await world.tools.record_card_expenses("7", "2026-12", [line("tx-1")], action_key="k1")
    sent = len(world.boond.sent)
    again = await world.tools.record_card_expenses("7", "2026-12", [line("tx-1")], action_key="k2")
    assert [o["outcome"] for o in again["lines"]] == ["already_there"]
    # the person's agency, its types, the person's reports, the report: four reads, no write
    assert [m for m, _, _ in world.boond.sent[sent:]] == ["GET", "GET", "GET", "GET"]


async def test_a_month_without_a_report_is_created_for_the_person(world: World) -> None:
    answer = await world.tools.record_card_expenses("7", "2027-01", [line("tx-1", day="2027-01-05")], action_key="k")
    assert answer["report_created"] is True and answer["added"] == 1
    posts = [body for method, _, body in world.boond.sent if method == "POST"]
    assert posts == [
        {
            "data": {
                "type": "expensesreport",
                "attributes": {"term": "2027-01"},
                "relationships": {"resource": {"data": {"id": "7", "type": "resource"}}},
            }
        }
    ]


async def test_a_report_another_call_created_first_is_used(world: World) -> None:
    world.boond.create_fails = True
    report = await world.writer.create_expense_report("7", "2027-02")
    assert report["month"] == "2027-02" and report["editable"] is True


async def test_a_report_no_longer_a_draft_is_not_written(world: World) -> None:
    world.boond.reports["70"]["attributes"]["state"] = "waitingForValidation"
    answer = await world.tools.record_card_expenses("7", "2026-12", [line("tx-1")], action_key="k")
    assert answer["lines"][0]["reason"].startswith("report_submitted: ") and puts(world.boond) == []
    with pytest.raises(Conflict, match="report_submitted"):
        await world.writer.append_expense_lines("70", [])


async def test_a_put_that_loses_a_receipt_is_said_not_hidden(world: World) -> None:
    """If BoondManager's PUT dropped what it was not sent (a line's receipt), the read after the write says so."""
    world.boond.replace_drops = True
    with pytest.raises(BackendError, match="501"):
        await world.tools.record_card_expenses("7", "2026-12", [line("tx-1")], action_key="k")


async def test_every_call_is_counted(world: World) -> None:
    await world.tools.record_card_expenses("7", "2026-12", [line("tx-1")], action_key="k")
    # the person, the agency's types, the person's reports, the report, the report again just before the PUT, the
    # PUT, and the read after it
    assert world.counter.used == len(world.boond.sent) == 7
