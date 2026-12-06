# SPDX-License-Identifier: Apache-2.0
"""A seeded BoondManager, in memory, speaking the vendor's dialect (JSON:API envelopes, `X-Jwt-Client-Boondmanager`).

An invented firm, Boréal Conseil, with two agencies (Paris and Brussels). The scenes the profile asks a provider's
fake for (PROFILE.md, "A provider's obligations"), all in November 2026:

- a missing timesheet: Eden Moreau is on a delivery that overlaps the month and has no timesheet for it;
- an order with too little left: CMD-2026-002 has 1 000.00 remaining;
- an expense line without a receipt: Lou Bernard's report of the month has no file.

One expense title carries an IBAN someone typed into it, which the server must mask, and absence titles carry the
reasons people gave, which the server must never return.

It serves only the routes the server calls. `calls` records each request (method, path), so a test can prove that
a refused call sent nothing.
"""

from __future__ import annotations

import copy
import json
from typing import Any
from urllib.parse import parse_qs

import httpx

from .client import client_jwt

JWT = client_jwt("fake-user-token", "fake-client-token", "fake-client-key")
PERIOD = "2026-11"


def _rel(kind: str, ident: str | None) -> dict[str, Any]:
    return {"data": {"id": ident, "type": kind} if ident else None}


def _resource(
    ident: str, first: str, last: str, type_of: int, agency: str, manager: str | None, state: int = 1
) -> dict[str, Any]:
    return {
        "id": ident,
        "type": "resource",
        "attributes": {
            "firstName": first,
            "lastName": last,
            "typeOf": type_of,
            "state": state,
            "email1": f"{first}.{last}@boreal-conseil.example".lower(),
            "title": "Consultant",
        },
        "relationships": {"mainManager": _rel("resource", manager), "agency": _rel("agency", agency)},
    }


def _delivery(ident: str, project: str, person: str, start: str, end: str, price: float, cost: float) -> dict[str, Any]:
    return {
        "id": ident,
        "type": "delivery",
        "attributes": {
            "title": "Consulting",
            "startDate": start,
            "endDate": end,
            "averageDailyPriceExcludingTax": price,
            "averageDailyCost": cost,
            "numberOfDaysInvoicedOrQuantity": 200,
            "numberOfDaysFree": 0,
        },
        "relationships": {"project": _rel("project", project), "dependsOn": _rel("resource", person)},
    }


def _time(
    ident: str, report: str, day: str, duration: float, activity: str, delivery: str | None, project: str | None
) -> dict[str, Any]:
    return {
        "id": ident,
        "type": "time",
        "attributes": {
            "category": "regular",
            "workUnitType": {"reference": 1, "activityType": activity, "name": activity.title()},
            "startDate": day,
            "duration": duration,
        },
        "relationships": {
            "timesReport": _rel("timesreport", report),
            "delivery": _rel("delivery", delivery),
            "project": _rel("project", project),
        },
    }


def _expense(
    ident: str,
    report: dict[str, Any],
    day: str,
    kind: str,
    amount: float,
    tax: float,
    rebilled: bool,
    project: str,
    title: str | None = None,
) -> dict[str, Any]:
    return {
        "id": ident,
        "type": "expense",
        "attributes": {
            "category": "actual",
            "expenseType": {"reference": 1, "taxRate": 10.0, "name": kind},
            "startDate": day,
            "reinvoiced": rebilled,
            "amountIncludingTax": amount,
            "tax": tax,
            "title": title or f"{kind} — {project}",
            "currency": 0,
            "expensesReport": report,
            "project": {"id": project, "reference": project},
        },
    }


def _report(ident: str, term: str, state: str, person: str, first: str, last: str, agency: str) -> dict[str, Any]:
    return {
        "id": ident,
        "term": term,
        "state": state,
        "agency": {"id": agency, "name": "Boréal Conseil"},
        "resource": {"id": person, "firstName": first, "lastName": last},
    }


def _invoice(ident: str, order: str, reference: str, state: int, day: str, start: str, amount: float) -> dict[str, Any]:
    return {
        "id": ident,
        "type": "invoice",
        "attributes": {
            "date": day,
            "expectedPaymentDate": "2026-12-30" if state else "",
            "turnoverInvoicedExcludingTax": amount,
            "turnoverInvoicedIncludingTax": round(amount * 1.2, 2),
            "isCreditNote": False,
            "reference": reference,
            "state": state,
            "currency": 0,
            "startDate": start,
            "endDate": start[:8] + "30",
        },
        "relationships": {"order": _rel("order", order)},
    }


def seed() -> dict[str, list[dict[str, Any]]]:
    alex = _report("90", PERIOD, "waitingForValidation", "2", "Alex", "Durand", "1")
    lou = _report("93", PERIOD, "waitingForValidation", "4", "Lou", "Bernard", "2")
    alex_october = _report("95", "2026-10", "validated", "2", "Alex", "Durand", "1")
    return {
        "agencies": [
            {
                "id": "1",
                "type": "agency",
                "attributes": {"name": "Boréal Conseil Paris", "country": "France", "currency": 0},
            },
            {
                "id": "2",
                "type": "agency",
                "attributes": {"name": "Boréal Conseil Bruxelles", "country": "Belgique", "currency": 0},
            },
        ],
        "resources": [
            _resource("1", "Camille", "Martin", 0, "1", None),
            _resource("2", "Alex", "Durand", 0, "1", "1"),
            _resource("3", "Sam", "Petit", 1, "1", "1"),
            _resource("4", "Lou", "Bernard", 0, "2", "1"),
            _resource("5", "Noa", "Leroy", 0, "1", "1", state=0),
            _resource("6", "Eden", "Moreau", 0, "2", "1"),
        ],
        "companies": [
            {
                "id": "10",
                "type": "company",
                "attributes": {"name": "Lumen Retail", "state": 1, "country": "France"},
                "relationships": {"agency": _rel("agency", "1")},
            },
            {
                "id": "11",
                "type": "company",
                "attributes": {"name": "Brixel Logistics", "state": 1, "country": "Belgique"},
                "relationships": {"agency": _rel("agency", "2")},
            },
            {
                "id": "12",
                "type": "company",
                "attributes": {"name": "Nimbus Prospect", "state": 0, "country": "France"},
                "relationships": {"agency": _rel("agency", "1")},
            },
        ],
        "contacts": [
            {
                "id": "20",
                "type": "contact",
                "attributes": {
                    "firstName": "Inès",
                    "lastName": "Fontaine",
                    "email1": "ines.fontaine@lumen-retail.example",
                },
                "relationships": {"company": _rel("company", "10")},
            },
            {
                "id": "21",
                "type": "contact",
                "attributes": {
                    "firstName": "Pieter",
                    "lastName": "Janssens",
                    "email1": "pieter.janssens@brixel.example",
                },
                "relationships": {"company": _rel("company", "11")},
            },
        ],
        "projects": [
            {
                "id": "30",
                "type": "project",
                "attributes": {"reference": "PRJ-2026-001", "startDate": "2026-01-05", "endDate": "2027-06-30"},
                "relationships": {
                    "company": _rel("company", "10"),
                    "agency": _rel("agency", "1"),
                    "mainManager": _rel("resource", "1"),
                },
            },
            {
                "id": "31",
                "type": "project",
                "attributes": {"reference": "PRJ-2026-002", "startDate": "2026-03-02", "endDate": "2027-03-31"},
                "relationships": {
                    "company": _rel("company", "11"),
                    "agency": _rel("agency", "2"),
                    "mainManager": _rel("resource", "1"),
                },
            },
            {
                "id": "32",
                "type": "project",
                "attributes": {"reference": "PRJ-2025-007", "startDate": "2025-01-06", "endDate": "2025-06-30"},
                "relationships": {
                    "company": _rel("company", "10"),
                    "agency": _rel("agency", "1"),
                    "mainManager": _rel("resource", "1"),
                },
            },
        ],
        "orders": [
            {
                "id": "40",
                "type": "order",
                "attributes": {
                    "number": "CMD-2026-001",
                    "reference": "PO-4471",
                    "date": "2026-01-02",
                    "state": 1,
                    "turnoverOrderedExcludingTax": 120000.0,
                    "turnoverInvoicedExcludingTax": 60000.0,
                    "deltaInvoicedExcludingTax": 60000.0,
                },
                "relationships": {"project": _rel("project", "30")},
            },
            {
                "id": "41",
                "type": "order",
                "attributes": {
                    "number": "CMD-2026-002",
                    "reference": "BX-2026-17",
                    "date": "2026-02-20",
                    "state": 1,
                    "turnoverOrderedExcludingTax": 50000.0,
                    "turnoverInvoicedExcludingTax": 49000.0,
                    "deltaInvoicedExcludingTax": 1000.0,
                },
                "relationships": {"project": _rel("project", "31")},
            },
            {
                "id": "42",
                "type": "order",
                "attributes": {
                    "number": "CMD-2025-009",
                    "reference": "PO-3920",
                    "date": "2024-12-15",
                    "state": 1,
                    "turnoverOrderedExcludingTax": 30000.0,
                    "turnoverInvoicedExcludingTax": 30000.0,
                    "deltaInvoicedExcludingTax": 0.0,
                },
                "relationships": {"project": _rel("project", "32")},
            },
        ],
        "deliveries": [
            _delivery("50", "30", "2", "2026-01-05", "2027-06-30", 850.0, 520.0),
            _delivery("51", "30", "3", "2026-01-05", "2027-06-30", 900.0, 650.0),
            _delivery("52", "31", "4", "2026-03-02", "2027-03-31", 780.0, 470.0),
            _delivery("53", "31", "6", "2026-09-01", "2027-03-31", 700.0, 430.0),
            _delivery("54", "32", "2", "2025-01-06", "2025-06-30", 820.0, 500.0),
        ],
        "times_reports": [
            {
                "id": "60",
                "type": "timesreport",
                "attributes": {"term": PERIOD, "state": "validated", "closed": True},
                "relationships": {"resource": _rel("resource", "2"), "agency": _rel("agency", "1")},
            },
            {
                "id": "61",
                "type": "timesreport",
                "attributes": {"term": PERIOD, "state": "waitingForValidation", "closed": False},
                "relationships": {"resource": _rel("resource", "3"), "agency": _rel("agency", "1")},
            },
            {
                "id": "62",
                "type": "timesreport",
                "attributes": {"term": PERIOD, "state": "savedAndNoValidation", "closed": False},
                "relationships": {"resource": _rel("resource", "4"), "agency": _rel("agency", "2")},
            },
            {
                "id": "63",
                "type": "timesreport",
                "attributes": {"term": "2026-10", "state": "validated", "closed": True},
                "relationships": {"resource": _rel("resource", "6"), "agency": _rel("agency", "2")},
            },
        ],
        "times": [
            _time("t1", "60", "2026-11-02", 15.0, "production", "50", "30"),
            _time("t2", "60", "2026-11-23", 5.0, "absence", None, None),
            _time("t3", "61", "2026-11-02", 20.0, "production", "51", "30"),
            _time("t4", "62", "2026-11-02", 18.0, "production", "52", "31"),
            _time("t5", "62", "2026-11-12", 2.0, "absence", None, None),
            _time("t6", "63", "2026-10-01", 21.0, "production", "53", "31"),
        ],
        "invoices": [
            _invoice("70", "40", "FAC-2026-0041", 1, "2026-10-31", "2026-10-01", 17000.0),
            _invoice("71", "41", "FAC-2026-0038", 2, "2026-09-30", "2026-09-01", 15600.0),
            _invoice("72", "40", "FAC-2026-0044", 0, "2026-11-30", "2026-11-01", 12750.0),
        ],
        "absences": [
            {
                "id": "80",
                "type": "absence",
                "attributes": {
                    "startDate": "2026-11-23",
                    "endDate": "2026-11-27",
                    "duration": 5.0,
                    "workUnitType": {"reference": 20, "activityType": "absence", "name": "Paid leave"},
                    "title": "Family holiday",
                    "absencesReport": {"id": "1", "state": "validated", "resource": {"id": "2"}},
                },
            },
            {
                "id": "81",
                "type": "absence",
                "attributes": {
                    "startDate": "2026-11-12",
                    "endDate": "2026-11-13",
                    "duration": 2.0,
                    "workUnitType": {"reference": 22, "activityType": "absence", "name": "Sick leave"},
                    "title": "Flu, doctor's note sent",
                    "absencesReport": {"id": "2", "state": "validated", "resource": {"id": "4"}},
                },
            },
            {
                "id": "82",
                "type": "absence",
                "attributes": {
                    "startDate": "2026-11-06",
                    "endDate": "2026-11-06",
                    "duration": 1.0,
                    "workUnitType": {"reference": 21, "activityType": "absence", "name": "RTT"},
                    "title": "",
                    "absencesReport": {"id": "3", "state": "waitingForValidation", "resource": {"id": "6"}},
                },
            },
            {
                "id": "83",
                "type": "absence",
                "attributes": {
                    "startDate": "2026-10-05",
                    "endDate": "2026-10-06",
                    "duration": 2.0,
                    "workUnitType": {"reference": 20, "activityType": "absence", "name": "Paid leave"},
                    "title": "",
                    "absencesReport": {"id": "4", "state": "validated", "resource": {"id": "2"}},
                },
            },
        ],
        "expenses": [
            _expense("91", alex, "2026-11-04", "Meals", 46.88, 4.26, False, "30"),
            _expense(
                "92",
                alex,
                "2026-11-05",
                "Transport",
                96.58,
                8.78,
                True,
                "30",
                title="Train Paris-Lille, refund to FR76 3000 6000 0112 3456 7890 189",
            ),
            _expense("94", lou, "2026-11-17", "Hotel", 180.0, 16.36, True, "31"),
            _expense("96", alex_october, "2026-10-14", "Meals", 22.5, 2.05, False, "30"),
        ],
        #: The files attached to each expenses report (Lou's has none).
        "expense_files": [{"id": "90", "files": ["f1"]}, {"id": "93", "files": []}, {"id": "95", "files": ["f2"]}],
    }


class FakeBoond:
    """An httpx transport handler: `httpx.MockTransport(FakeBoond())`."""

    def __init__(self) -> None:
        self.data = seed()
        self.calls: list[tuple[str, str]] = []

    # ── helpers ──

    @staticmethod
    def _meta() -> dict[str, Any]:
        return {"version": "fake", "isLogged": True, "language": "en"}

    def _error(self, status: int, detail: str, code: str | None = None) -> httpx.Response:
        entry = {"status": str(status), "code": code or str(status), "detail": detail}
        return httpx.Response(status, json={"meta": {**self._meta(), "isLogged": False}, "errors": [entry]})

    def _list(self, rows: list[dict[str, Any]], query: dict[str, str]) -> httpx.Response:
        page, size = int(query.get("page", "1")), int(query.get("maxResults", "30"))
        chunk = rows[(page - 1) * size : page * size]
        return httpx.Response(
            200, json={"meta": {**self._meta(), "totals": {"rows": len(rows)}}, "data": copy.deepcopy(chunk)}
        )

    def _one(self, key: str, ident: str) -> dict[str, Any] | None:
        return next((row for row in self.data[key] if row["id"] == ident), None)

    def _detail(self, row: dict[str, Any] | None) -> httpx.Response:
        if row is None:
            return self._error(404, "HTTP 404")
        return httpx.Response(200, json={"meta": self._meta(), "data": copy.deepcopy(row)})

    # ── routes ──

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        self.calls.append((request.method, path))
        if request.headers.get("X-Jwt-Client-Boondmanager") != JWT:
            return self._error(401, "HTTP 401")
        query = {key: values[-1] for key, values in parse_qs(request.url.query.decode()).items()}
        parts = [part for part in path.split("/") if part]
        if request.method == "GET":
            return self._get(parts, query)
        if request.method == "POST" and parts == ["invoices"]:
            return self._create_invoice(json.loads(request.content or b"{}"))
        if request.method == "POST" and len(parts) == 3 and parts[0] == "expenses-reports" and parts[2] == "validate":
            return self._validate(parts[1], query)
        if request.method == "DELETE" and len(parts) == 2 and parts[0] == "invoices":
            return self._delete_invoice(parts[1])
        return self._error(405, "HTTP 405")

    def _get(self, parts: list[str], query: dict[str, str]) -> httpx.Response:
        collections = {
            "agencies": "agencies",
            "resources": "resources",
            "companies": "companies",
            "contacts": "contacts",
            "projects": "projects",
            "orders": "orders",
            "invoices": "invoices",
            "absences": "absences",
            "expenses": "expenses",
        }
        if parts == ["application", "current-user"]:
            return httpx.Response(200, json={"meta": self._meta(), "data": {"id": "1", "type": "resource"}})
        if len(parts) == 1 and parts[0] in collections:
            return self._list(self.data[collections[parts[0]]], query)
        if parts == ["times-reports"]:
            if "startMonth" not in query or "endMonth" not in query:
                return self._error(422, "1017 - Missing required attribute", "1017")
            rows = [
                r
                for r in self.data["times_reports"]
                if query["startMonth"] <= r["attributes"]["term"] <= query["endMonth"]
            ]
            return self._list(rows, query)
        if parts == ["times"]:
            rows = self.data["times"]
            if query.get("period") == "inProgress":
                low, high = query.get("startDate", ""), query.get("endDate", "9999")
                rows = [r for r in rows if low <= r["attributes"]["startDate"] <= high]
            return self._list(rows, query)
        if parts == ["deliveries"]:
            return self._error(405, "HTTP 405")
        if len(parts) == 2 and parts[0] in collections:
            return self._detail(self._one(collections[parts[0]], parts[1]))
        if len(parts) == 2 and parts[0] in ("deliveries", "times-reports"):
            return self._detail(self._one(parts[0].replace("-", "_"), parts[1]))
        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "productivity":
            if self._one("projects", parts[1]) is None:
                return self._error(404, "HTTP 404")
            rows = [d for d in self.data["deliveries"] if d["relationships"]["project"]["data"]["id"] == parts[1]]
            return self._list(rows, {"maxResults": "500"})
        if len(parts) == 2 and parts[0] == "expenses-reports":
            return self._detail(self._expenses_report(parts[1]))
        return self._error(404, "HTTP 404")

    def _expenses_report(self, ident: str) -> dict[str, Any] | None:
        rows = [e for e in self.data["expenses"] if e["attributes"]["expensesReport"]["id"] == ident]
        if not rows:
            return None
        report = rows[0]["attributes"]["expensesReport"]
        files: list[dict[str, Any]] = next((f["files"] for f in self.data["expense_files"] if f["id"] == ident), [])
        return {
            "id": ident,
            "type": "expensesreport",
            "attributes": {"term": report["term"], "state": report["state"]},
            "relationships": {
                "resource": _rel("resource", report["resource"]["id"]),
                "files": {"data": [{"id": f, "type": "document"} for f in files]},
            },
        }

    def _validate(self, ident: str, query: dict[str, str]) -> httpx.Response:
        report = self._expenses_report(ident)
        if report is None:
            return self._error(404, "HTTP 404")
        if not query.get("expectedValidator"):
            return self._error(422, "1017 - Missing required attribute", "1017")
        if report["attributes"]["state"] != "waitingForValidation":
            return self._error(422, "the expenses report is not waiting for validation")
        for row in self.data["expenses"]:
            if row["attributes"]["expensesReport"]["id"] == ident:
                row["attributes"]["expensesReport"]["state"] = "validated"
        return self._detail(self._expenses_report(ident))

    def _create_invoice(self, body: dict[str, Any]) -> httpx.Response:
        data = body.get("data") or {}
        order_id = ((data.get("relationships") or {}).get("order") or {}).get("data", {}).get("id")
        order = self._one("orders", str(order_id))
        if order is None:
            return self._error(422, "order: unknown order")
        attrs = data.get("attributes") or {}
        records = attrs.get("invoiceRecords") or []
        amount = round(sum(float(r["amountExcludingTax"]) * float(r["quantity"]) for r in records), 2)
        remaining = order["attributes"]["deltaInvoicedExcludingTax"]
        if amount > remaining:
            return self._error(
                422,
                "4324 - This invoice cannot be created because it would exceed the ordered turnover of a capped order",
                "4324",
            )
        ident = str(max(int(i["id"]) for i in self.data["invoices"]) + 1)
        invoice = _invoice(
            ident, str(order_id), f"FAC-2026-{int(ident):04d}", 0, attrs["date"], attrs["startDate"], amount
        )
        invoice["attributes"]["endDate"] = attrs["endDate"]
        invoice["attributes"]["invoiceRecords"] = records
        self.data["invoices"].append(invoice)
        order["attributes"]["deltaInvoicedExcludingTax"] = round(remaining - amount, 2)
        order["attributes"]["turnoverInvoicedExcludingTax"] += amount
        return self._detail(invoice)

    def _delete_invoice(self, ident: str) -> httpx.Response:
        invoice = self._one("invoices", ident)
        if invoice is None:
            return self._error(404, "HTTP 404")
        if invoice["attributes"]["state"] != 0:
            return self._error(422, "only a draft invoice can be deleted")
        self.data["invoices"].remove(invoice)
        order = self._one("orders", invoice["relationships"]["order"]["data"]["id"])
        if order is not None:
            amount = invoice["attributes"]["turnoverInvoicedExcludingTax"]
            order["attributes"]["deltaInvoicedExcludingTax"] += amount
            order["attributes"]["turnoverInvoicedExcludingTax"] -= amount
        return httpx.Response(200, json={"meta": self._meta()})
