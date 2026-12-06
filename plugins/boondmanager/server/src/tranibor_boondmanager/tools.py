# SPDX-License-Identifier: Apache-2.0
"""The `time-billing/time-billing@1` tools over BoondManager's REST API.

How each record maps (the procedure's table says the same to an administrator):

- an entity is a BoondManager agency; a person a resource (`typeOf` 0 employee, 1 freelancer); a client a
  company in state 1; a project, an order, a timesheet (`/times-reports` and its `/times` rows), an invoice, an
  absence and an expense line are the vendor's own;
- deliveries are read per project (`GET /projects/{id}/productivity`, then `GET /deliveries/{id}` for the rates):
  BoondManager answers 405 to a list of deliveries. An order belongs to a project, not to a delivery, so a
  delivery's `order_id` is its project's order when the project has exactly one, else null;
- a project is `closed` once its end date is past; an order is `closed` with its project.

Everything the profile asks that BoondManager does not hold is null or empty, never invented: a person's dates,
a client's registration and VAT numbers, a contact's language and billing flag, an order's proof-of-delivery
requirement, a merchant. Every record is third-party data.
"""

from __future__ import annotations

import asyncio
import calendar
from collections.abc import Awaitable, Callable, Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import BoondClient
from .config import Settings
from .errors import Conflict, NotFound, NotSupported, Refused
from .rules import Writes, days, money, page

PROVIDER = "boondmanager"
MAX_PROJECTS_WALKED = 300
FETCH_AT_ONCE = 8
CURRENCIES = {0: "EUR", 1: "USD", 2: "GBP", 3: "CHF"}
COUNTRIES = {
    "france": "FR",
    "belgique": "BE",
    "belgium": "BE",
    "belgië": "BE",
    "luxembourg": "LU",
    "suisse": "CH",
    "switzerland": "CH",
    "united states": "US",
    "états-unis": "US",
    "usa": "US",
    "singapore": "SG",
    "singapour": "SG",
    "united kingdom": "GB",
    "royaume-uni": "GB",
    "germany": "DE",
    "allemagne": "DE",
    "spain": "ES",
    "espagne": "ES",
    "italy": "IT",
    "italie": "IT",
    "netherlands": "NL",
    "pays-bas": "NL",
}
TIMESHEET_STATES = {
    "savedAndNoValidation": "draft",
    "waitingForValidation": "submitted",
    "validated": "validated",
    "rejected": "rejected",
}
EXPENSE_STATES = {**TIMESHEET_STATES, "paid": "settled"}
ABSENCE_STATES = {"waitingForValidation": "requested", "validated": "validated", "rejected": "rejected"}
INVOICE_STATES = {0: "draft", 1: "issued", 2: "paid"}
LINE_KINDS = {"production": "work", "absence": "absence", "internal": "internal"}
ABSENCE_KINDS = (
    (("sick", "maladie"), "sick_leave"),
    (("rtt", "reduced", "réduction"), "reduced_hours"),
    (("unpaid", "sans solde"), "unpaid_leave"),
    (("parental", "maternit", "paternit"), "parental_leave"),
    (("paid", "congé", "conge", "cp"), "paid_leave"),
)
CENT = Decimal("0.01")


def _rel(row: dict[str, Any], name: str) -> str | None:
    data = ((row.get("relationships") or {}).get(name) or {}).get("data")
    return str(data["id"]) if isinstance(data, dict) and data.get("id") is not None else None


def _int(value: Any) -> int:
    """A Boond dictionary id; -1 when absent or not a number, so no mapping matches it."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _records(raw: Any) -> list[tuple[str, Decimal, Decimal]]:
    """A draft's lines as (description, quantity, unit price), to recognise the one a call already created."""
    out = []
    for record in raw if isinstance(raw, list) else []:
        try:
            out.append(
                (
                    str(record.get("description") or "").strip(),
                    Decimal(str(record.get("quantity"))),
                    Decimal(str(record.get("amountExcludingTax"))).quantize(CENT),
                )
            )
        except (AttributeError, ArithmeticError):
            return []
    return out


def _attrs(row: dict[str, Any]) -> dict[str, Any]:
    attrs = row.get("attributes")
    return attrs if isinstance(attrs, dict) else {}


def _country(name: Any) -> str | None:
    return COUNTRIES.get(str(name or "").strip().lower())


def _currency(code: Any) -> str:
    # ISO 4217's "no currency" for a code this server does not know: never a guess.
    return CURRENCIES.get(code if isinstance(code, int) else 0, "XXX")


def _period_bounds(period: str) -> tuple[str, str]:
    year, month = int(period[:4]), int(period[5:7])
    return f"{period}-01", f"{period}-{calendar.monthrange(year, month)[1]:02d}"


def _overlaps(start: str | None, end: str | None, low: str, high: str) -> bool:
    return (not start or start <= high) and (not end or end >= low)


def _absence_kind(name: Any) -> str:
    text = str(name or "").lower()
    return next((kind for needles, kind in ABSENCE_KINDS if any(n in text for n in needles)), "other")


def _decimal(value: str, name: str) -> Decimal:
    try:
        number = Decimal(value)
    except InvalidOperation as error:
        raise Refused(f"`{name}` is not a decimal number as text") from error
    if number < 0 or number != number.quantize(CENT):
        raise Refused(f"`{name}` is a positive decimal with at most two decimals")
    return number


class BoondTools:
    def __init__(self, client: BoondClient, settings: Settings, today: Callable[[], date] = date.today) -> None:
        self.client = client
        self.settings = settings
        self.today = today
        self.writes = Writes()

    # ── shared reads ─────────────────────────────────────────────────────────

    def _served(self, entity: str | None) -> bool:
        return not self.settings.entities or entity in self.settings.entities

    async def _agencies(self) -> list[dict[str, Any]]:
        return [a for a in await self.client.all("/agencies") if self._served(str(a["id"]))]

    async def _people(self) -> dict[str, dict[str, Any]]:
        return {str(r["id"]): self._person(r) for r in await self.client.all("/resources")}

    async def _projects(self) -> dict[str, dict[str, Any]]:
        return {str(p["id"]): self._project(p) for p in await self.client.all("/projects")}

    @staticmethod
    async def _gather(calls: Iterable[Awaitable[dict[str, Any]]]) -> list[dict[str, Any]]:
        """At most FETCH_AT_ONCE calls in flight."""
        limit = asyncio.Semaphore(FETCH_AT_ONCE)

        async def one(call: Awaitable[dict[str, Any]]) -> dict[str, Any]:
            async with limit:
                return await call

        return list(await asyncio.gather(*(one(c) for c in calls)))

    # ── mappings ─────────────────────────────────────────────────────────────

    @staticmethod
    def _person(raw: dict[str, Any]) -> dict[str, Any]:
        a = _attrs(raw)
        kind = {0: "employee", 1: "freelancer"}.get(_int(a.get("typeOf")), "other")
        return {
            "id": str(raw["id"]),
            "display_name": f"{a.get('firstName', '')} {a.get('lastName', '')}".strip() or f"Resource {raw['id']}",
            "email": a.get("email1") or None,
            "kind": kind,
            "entity_id": _rel(raw, "agency"),
            "manager_person_id": _rel(raw, "mainManager"),
            "active": a.get("state") != 0,
            "start_date": None,
            "end_date": None,
        }

    def _project(self, raw: dict[str, Any]) -> dict[str, Any]:
        a = _attrs(raw)
        end = a.get("endDate") or None
        return {
            "id": str(raw["id"]),
            "reference": a.get("reference") or None,
            "title": a.get("reference") or f"Project {raw['id']}",
            "client_id": _rel(raw, "company") or "",
            "entity_id": _rel(raw, "agency"),
            "manager_person_id": _rel(raw, "mainManager"),
            "state": "closed" if end and end < self.today().isoformat() else "open",
            "start_date": a.get("startDate") or None,
            "end_date": end,
            "_currency": _currency(a.get("currency")),
        }

    @staticmethod
    def _public(project: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in project.items() if not k.startswith("_")}

    @staticmethod
    def _client(raw: dict[str, Any], contacts: list[dict[str, Any]]) -> dict[str, Any]:
        a = _attrs(raw)
        return {
            "id": str(raw["id"]),
            "name": str(a.get("name") or f"Company {raw['id']}"),
            "country": _country(a.get("country")),
            "registration_number": None,
            "vat_number": None,
            "entity_id": _rel(raw, "agency"),
            "contacts": [
                {
                    "id": str(c["id"]),
                    "name": f"{_attrs(c).get('firstName', '')} {_attrs(c).get('lastName', '')}".strip(),
                    "email": _attrs(c).get("email1") or None,
                    "language": None,
                    "billing": False,
                }
                for c in contacts
                if _rel(c, "company") == str(raw["id"])
            ],
        }

    @staticmethod
    def _order(raw: dict[str, Any], projects: dict[str, dict[str, Any]]) -> dict[str, Any]:
        a = _attrs(raw)
        project = projects.get(_rel(raw, "project") or "", {})
        return {
            "id": str(raw["id"]),
            "reference": a.get("reference") or None,
            "title": a.get("number") or None,
            "client_id": project.get("client_id") or "",
            "project_id": _rel(raw, "project"),
            "entity_id": project.get("entity_id"),
            "currency": project.get("_currency", "EUR"),
            "amount": money(a.get("turnoverOrderedExcludingTax")),
            "invoiced": money(a.get("turnoverInvoicedExcludingTax")),
            "remaining": money(a.get("deltaInvoicedExcludingTax")),
            "state": project.get("state", "open"),
            "start_date": a.get("date") or None,
            "end_date": project.get("end_date"),
            "delivery_proof_required": None,
        }

    @staticmethod
    def _invoice(raw: dict[str, Any], orders: dict[str, dict[str, Any]], with_lines: bool) -> dict[str, Any]:
        a = _attrs(raw)
        order = orders.get(_rel(raw, "order") or "", {})
        state = INVOICE_STATES.get(_int(a.get("state")), "issued")
        excl, incl = (
            Decimal(money(a.get("turnoverInvoicedExcludingTax"))),
            Decimal(money(a.get("turnoverInvoicedIncludingTax"))),
        )
        invoice: dict[str, Any] = {
            "id": str(raw["id"]),
            "number": None if state == "draft" else (a.get("reference") or None),
            "client_id": order.get("client_id") or "",
            "order_id": _rel(raw, "order"),
            "entity_id": order.get("entity_id"),
            "state": state,
            "period": (a.get("startDate") or "")[:7] or None,
            "issue_date": None if state == "draft" else (a.get("date") or None),
            "due_date": a.get("expectedPaymentDate") or None,
            "currency": order.get("currency", "EUR"),
            "amount": str(excl),
            "tax_amount": str(incl - excl),
            "amount_incl_tax": str(incl),
        }
        if with_lines:
            invoice["lines"] = [
                {
                    "description": str(r.get("description") or ""),
                    "quantity": days(r.get("quantity")),
                    "unit_price": money(r.get("amountExcludingTax")),
                    "amount": money(Decimal(money(r.get("amountExcludingTax"))) * Decimal(str(r.get("quantity") or 0))),
                    "delivery_id": None,
                }
                for r in a.get("invoiceRecords") or []
                if isinstance(r, dict)
            ]
        return invoice

    # ── reads ────────────────────────────────────────────────────────────────

    async def get_provider(self) -> dict[str, Any]:
        return {
            "instance": self.settings.instance,
            "provider": PROVIDER,
            "entities": [
                {
                    "id": str(a["id"]),
                    "name": str(_attrs(a).get("name") or f"Agency {a['id']}"),
                    "country": _country(_attrs(a).get("country")),
                    "currency": _currency(_attrs(a).get("currency")),
                }
                for a in await self._agencies()
            ],
        }

    async def list_people(
        self,
        name: str | None,
        entity_id: str | None,
        kind: str | None,
        include_inactive: bool,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        query = {"name": name, "entity_id": entity_id, "kind": kind, "include_inactive": include_inactive}
        people = [
            p
            for p in (await self._people()).values()
            if self._served(p["entity_id"])
            and (not name or name.lower() in p["display_name"].lower())
            and (not entity_id or p["entity_id"] == entity_id)
            and (not kind or p["kind"] == kind)
            and (include_inactive or p["active"])
        ]
        people.sort(key=lambda p: (p["display_name"].lower(), p["id"]))
        chunk, following = page(people, limit, cursor, query)
        return {"people": chunk, "total": len(people), "next_cursor": following}

    async def get_person(self, person_id: str) -> dict[str, Any]:
        person = self._person(await self.client.item(f"/resources/{_id(person_id, 'person_id')}"))
        if not self._served(person["entity_id"]):
            raise NotFound(f"person {person_id} is not served by this instance")
        return {"person": person}

    async def list_clients(
        self, name: str | None, entity_id: str | None, limit: int | None, cursor: str | None
    ) -> dict[str, Any]:
        companies, contacts = await asyncio.gather(self.client.all("/companies"), self.client.all("/contacts"))
        clients = [
            self._client(c, contacts)
            for c in companies
            if _attrs(c).get("state") == 1 and self._served(_rel(c, "agency"))
        ]
        clients = [
            c
            for c in clients
            if (not name or name.lower() in c["name"].lower()) and (not entity_id or c["entity_id"] == entity_id)
        ]
        clients.sort(key=lambda c: (c["name"].lower(), c["id"]))
        chunk, following = page(clients, limit, cursor, {"name": name, "entity_id": entity_id})
        return {"clients": chunk, "total": len(clients), "next_cursor": following}

    async def get_client(self, client_id: str) -> dict[str, Any]:
        raw, contacts = await asyncio.gather(
            self.client.item(f"/companies/{_id(client_id, 'client_id')}"), self.client.all("/contacts")
        )
        if _attrs(raw).get("state") != 1 or not self._served(_rel(raw, "agency")):
            raise NotFound(f"client {client_id} is not a client served by this instance")
        return {"client": self._client(raw, contacts)}

    async def list_projects(
        self, client_id: str | None, entity_id: str | None, include_closed: bool, limit: int | None, cursor: str | None
    ) -> dict[str, Any]:
        projects = [
            self._public(p)
            for p in (await self._projects()).values()
            if self._served(p["entity_id"])
            and (not client_id or p["client_id"] == client_id)
            and (not entity_id or p["entity_id"] == entity_id)
            and (include_closed or p["state"] == "open")
        ]
        projects.sort(key=lambda p: int(p["id"]) if p["id"].isdigit() else p["id"])
        query = {"client_id": client_id, "entity_id": entity_id, "include_closed": include_closed}
        chunk, following = page(projects, limit, cursor, query)
        return {"projects": chunk, "total": len(projects), "next_cursor": following}

    async def get_project(self, project_id: str) -> dict[str, Any]:
        project = self._project(await self.client.item(f"/projects/{_id(project_id, 'project_id')}"))
        if not self._served(project["entity_id"]):
            raise NotFound(f"project {project_id} is not served by this instance")
        return {"project": self._public(project)}

    async def _orders(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        raw, projects = await asyncio.gather(self.client.all("/orders"), self._projects())
        return [self._order(o, projects) for o in raw], projects

    async def list_orders(
        self,
        client_id: str | None,
        project_id: str | None,
        entity_id: str | None,
        open_only: bool,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        orders = [
            o
            for o in (await self._orders())[0]
            if self._served(o["entity_id"])
            and (not client_id or o["client_id"] == client_id)
            and (not project_id or o["project_id"] == project_id)
            and (not entity_id or o["entity_id"] == entity_id)
            and (not open_only or o["state"] == "open")
        ]
        query = {"client_id": client_id, "project_id": project_id, "entity_id": entity_id, "open_only": open_only}
        chunk, following = page(orders, limit, cursor, query)
        return {"orders": chunk, "total": len(orders), "next_cursor": following}

    async def get_order(self, order_id: str) -> dict[str, Any]:
        raw, projects = await asyncio.gather(self.client.item(f"/orders/{_id(order_id, 'order_id')}"), self._projects())
        order = self._order(raw, projects)
        if not self._served(order["entity_id"]):
            raise NotFound(f"order {order_id} is not served by this instance")
        return {"order": order}

    # ── timesheets and deliveries ────────────────────────────────────────────

    def _timesheet(self, report: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
        lines = [
            {
                "date": str(_attrs(r).get("startDate") or ""),
                "kind": LINE_KINDS.get(str((_attrs(r).get("workUnitType") or {}).get("activityType")), "internal"),
                "days": days(_attrs(r).get("duration")),
                "project_id": _rel(r, "project"),
                "delivery_id": _rel(r, "delivery"),
            }
            for r in rows
            if _rel(r, "timesReport") == str(report["id"])
        ]
        worked = sum((Decimal(str(line["days"])) for line in lines if line["kind"] == "work"), Decimal(0))
        a = _attrs(report)
        return {
            "id": str(report["id"]),
            "person_id": _rel(report, "resource") or "",
            "period": str(a.get("term") or ""),
            "state": TIMESHEET_STATES.get(str(a.get("state")), "draft"),
            "worked_days": days(worked),
            "submitted_at": None,
            "validated_at": None,
            "lines": lines,
            "_entity": _rel(report, "agency"),
        }

    async def _deliveries(self, project_ids: list[str] | None) -> list[dict[str, Any]]:
        projects = await self._projects()
        wanted = [p for p in (project_ids if project_ids is not None else list(projects))]
        if len(wanted) > MAX_PROJECTS_WALKED:
            raise Refused(f"more than {MAX_PROJECTS_WALKED} projects to walk: filter by `project_id`")
        productivity = await self._gather(self.client.get(f"/projects/{pid}/productivity") for pid in wanted)
        ids = [str(row["id"]) for body in productivity for row in body.get("data") or [] if isinstance(row, dict)]
        details = await self._gather(self.client.item(f"/deliveries/{did}") for did in ids)
        raw_orders = await self.client.all("/orders")
        orders_of: dict[str, list[str]] = {}
        for order in raw_orders:
            orders_of.setdefault(_rel(order, "project") or "", []).append(str(order["id"]))
        out = []
        for detail in details:
            project_id = _rel(detail, "project") or ""
            project = projects.get(project_id, {})
            if not self._served(project.get("entity_id")):
                continue
            candidates = orders_of.get(project_id, [])
            a = _attrs(detail)
            out.append(
                {
                    "id": str(detail["id"]),
                    "person_id": _rel(detail, "dependsOn") or "",
                    "project_id": project_id,
                    "order_id": candidates[0] if len(candidates) == 1 else None,
                    "start_date": str(a.get("startDate") or ""),
                    "end_date": a.get("endDate") or None,
                    "currency": project.get("_currency", "EUR"),
                    "daily_rate": money(a.get("averageDailyPriceExcludingTax")),
                    "_daily_cost": money(a.get("averageDailyCost")),
                }
            )
        return out

    async def list_timesheets(
        self,
        period: str,
        person_id: str | None,
        project_id: str | None,
        entity_id: str | None,
        state: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        low, high = _period_bounds(_period(period))
        reports, rows, people, deliveries = await asyncio.gather(
            self.client.all("/times-reports", {"startMonth": period, "endMonth": period}),
            self.client.all("/times", {"period": "inProgress", "startDate": low, "endDate": high}),
            self._people(),
            self._deliveries(None),
        )
        sheets = [self._timesheet(r, rows) for r in reports]
        sheets = [
            s
            for s in sheets
            if s["period"] == period
            and self._served(s["_entity"] or people.get(s["person_id"], {}).get("entity_id"))
            and (not person_id or s["person_id"] == person_id)
            and (not project_id or any(line["project_id"] == project_id for line in s["lines"]))
            and (not entity_id or (s["_entity"] or people.get(s["person_id"], {}).get("entity_id")) == entity_id)
            and (not state or s["state"] == state)
        ]
        reporting = {s["person_id"] for s in (self._timesheet(r, rows) for r in reports) if s["period"] == period}
        expected = {
            d["person_id"]
            for d in deliveries
            if _overlaps(d["start_date"], d["end_date"], low, high)
            and (not project_id or d["project_id"] == project_id)
        }
        missing = sorted(
            pid
            for pid in expected - reporting
            if people.get(pid, {}).get("active")
            and self._served(people[pid]["entity_id"])
            and (not person_id or pid == person_id)
            and (not entity_id or people[pid]["entity_id"] == entity_id)
        )
        public = [{k: v for k, v in s.items() if not k.startswith("_")} for s in sheets]
        query = {
            "period": period,
            "person_id": person_id,
            "project_id": project_id,
            "entity_id": entity_id,
            "state": state,
        }
        chunk, following = page(public, limit, cursor, query)
        return {
            "period": period,
            "timesheets": chunk,
            "missing_person_ids": missing,
            "total": len(public),
            "next_cursor": following,
        }

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]:
        report = await self.client.item(f"/times-reports/{_id(timesheet_id, 'timesheet_id')}")
        term = str(_attrs(report).get("term") or "")
        if not _is_period(term):
            raise NotFound(f"timesheet {timesheet_id} has no period")
        low, high = _period_bounds(term)
        rows = await self.client.all("/times", {"period": "inProgress", "startDate": low, "endDate": high})
        sheet = self._timesheet(report, rows)
        if not self._served(sheet["_entity"]):
            raise NotFound(f"timesheet {timesheet_id} is not served by this instance")
        return {"timesheet": {k: v for k, v in sheet.items() if not k.startswith("_")}}

    async def list_deliveries(
        self,
        active_in: str | None,
        project_id: str | None,
        order_id: str | None,
        person_id: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        bounds = _period_bounds(_period(active_in)) if active_in else None
        deliveries, people = await asyncio.gather(
            self._deliveries([_id(project_id, "project_id")] if project_id else None), self._people()
        )
        out = []
        for d in deliveries:
            if bounds and not _overlaps(d["start_date"], d["end_date"], *bounds):
                continue
            if (order_id and d["order_id"] != order_id) or (person_id and d["person_id"] != person_id):
                continue
            freelancer = people.get(d["person_id"], {}).get("kind") == "freelancer"
            row = {k: v for k, v in d.items() if not k.startswith("_")}
            row["daily_cost"] = d["_daily_cost"] if freelancer else None
            out.append(row)
        out.sort(key=lambda d: (d["start_date"], d["id"]))
        query = {"active_in": active_in, "project_id": project_id, "order_id": order_id, "person_id": person_id}
        chunk, following = page(out, limit, cursor, query)
        return {"deliveries": chunk, "total": len(out), "next_cursor": following}

    # ── invoices ─────────────────────────────────────────────────────────────

    async def list_invoices(
        self,
        client_id: str | None,
        order_id: str | None,
        entity_id: str | None,
        state: str | None,
        issued_from: str | None,
        issued_to: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        raw, (orders, _) = await asyncio.gather(self.client.all("/invoices"), self._orders())
        by_id = {o["id"]: o for o in orders}
        invoices = [
            i
            for i in (self._invoice(r, by_id, with_lines=False) for r in raw)
            if self._served(i["entity_id"])
            and (not client_id or i["client_id"] == client_id)
            and (not order_id or i["order_id"] == order_id)
            and (not entity_id or i["entity_id"] == entity_id)
            and (not state or i["state"] == state)
            and (not issued_from or (i["issue_date"] or "") >= issued_from)
            and (not issued_to or (i["issue_date"] or "9999") <= issued_to)
        ]
        invoices.sort(key=lambda i: i["id"], reverse=True)
        invoices.sort(key=lambda i: (i["issue_date"] is None, "" if i["issue_date"] is None else _neg(i["issue_date"])))
        query = {
            "client_id": client_id,
            "order_id": order_id,
            "entity_id": entity_id,
            "state": state,
            "issued_from": issued_from,
            "issued_to": issued_to,
        }
        chunk, following = page(invoices, limit, cursor, query)
        return {"invoices": chunk, "total": len(invoices), "next_cursor": following}

    async def _get_invoice(self, invoice_id: str) -> dict[str, Any]:
        raw, (orders, _) = await asyncio.gather(
            self.client.item(f"/invoices/{_id(invoice_id, 'invoice_id')}"), self._orders()
        )
        invoice = self._invoice(raw, {o["id"]: o for o in orders}, with_lines=True)
        if not self._served(invoice["entity_id"]):
            raise NotFound(f"invoice {invoice_id} is not served by this instance")
        return invoice

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        return {"invoice": await self._get_invoice(invoice_id)}

    # ── absences and expenses ────────────────────────────────────────────────

    async def list_absences(
        self, period: str, person_id: str | None, entity_id: str | None, limit: int | None, cursor: str | None
    ) -> dict[str, Any]:
        low, high = _period_bounds(_period(period))
        raw, people = await asyncio.gather(self.client.all("/absences"), self._people())
        absences = []
        for row in raw:
            a = _attrs(row)
            report = a.get("absencesReport") or {}
            person = str((report.get("resource") or {}).get("id") or "")
            entity = people.get(person, {}).get("entity_id")
            if not _overlaps(a.get("startDate"), a.get("endDate"), low, high) or not self._served(entity):
                continue
            if (person_id and person != person_id) or (entity_id and entity != entity_id):
                continue
            absences.append(
                {
                    "id": str(row["id"]),
                    "person_id": person,
                    # The kind only: never the title a person typed, which may say why.
                    "kind": _absence_kind((a.get("workUnitType") or {}).get("name")),
                    "start_date": str(a.get("startDate") or ""),
                    "end_date": str(a.get("endDate") or ""),
                    "days": days(a.get("duration")),
                    "state": ABSENCE_STATES.get(str(report.get("state")), "requested"),
                }
            )
        absences.sort(key=lambda x: (x["start_date"], x["id"]))
        chunk, following = page(
            absences, limit, cursor, {"period": period, "person_id": person_id, "entity_id": entity_id}
        )
        return {"absences": chunk, "total": len(absences), "next_cursor": following}

    async def list_expense_lines(
        self,
        period: str,
        person_id: str | None,
        report_id: str | None,
        entity_id: str | None,
        state: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _period(period)
        raw, people, projects = await asyncio.gather(self.client.all("/expenses"), self._people(), self._projects())
        rows = [r for r in raw if str(_attrs(r).get("startDate") or "")[:7] == period]
        report_ids = sorted({str((_attrs(r).get("expensesReport") or {}).get("id")) for r in rows})
        reports = await self._gather(self.client.item(f"/expenses-reports/{rid}") for rid in report_ids)
        with_receipt = {
            str(r["id"]) for r in reports if ((r.get("relationships") or {}).get("files") or {}).get("data")
        }
        lines = []
        for row in rows:
            a = _attrs(row)
            report = a.get("expensesReport") or {}
            person = str((report.get("resource") or {}).get("id") or "")
            entity = people.get(person, {}).get("entity_id")
            project_id = str((a.get("project") or {}).get("id") or "") or None
            line = {
                "id": str(row["id"]),
                "report_id": str(report.get("id") or ""),
                "person_id": person,
                "date": str(a.get("startDate") or ""),
                "category": str((a.get("expenseType") or {}).get("name") or ""),
                "description": a.get("title") or None,
                "merchant": None,
                "currency": _currency(a.get("currency")),
                "amount_incl_tax": money(a.get("amountIncludingTax")),
                "tax_amount": money(a.get("tax")),
                "rebillable": bool(a.get("reinvoiced")),
                "project_id": project_id,
                "client_id": (projects.get(project_id or "", {}).get("client_id") or None),
                "receipt_attached": str(report.get("id")) in with_receipt,
                "state": EXPENSE_STATES.get(str(report.get("state")), "draft"),
            }
            if not self._served(entity):
                continue
            if (person_id and person != person_id) or (report_id and line["report_id"] != report_id):
                continue
            if (entity_id and entity != entity_id) or (state and line["state"] != state):
                continue
            lines.append(line)
        lines.sort(key=lambda x: (x["date"], x["id"]))
        query = {
            "period": period,
            "person_id": person_id,
            "report_id": report_id,
            "entity_id": entity_id,
            "state": state,
        }
        chunk, following = page(lines, limit, cursor, query)
        return {"lines": chunk, "total": len(lines), "next_cursor": following}

    # ── writes ───────────────────────────────────────────────────────────────

    async def create_invoice_draft(
        self,
        order_id: str,
        lines: list[dict[str, Any]],
        period: str | None,
        issue_date: str | None,
        note: str | None,
        action_key: str | None,
    ) -> dict[str, Any]:
        order_id = _id(order_id, "order_id")
        if not lines or len(lines) > 100:
            raise Refused("`lines` holds between 1 and 100 lines")
        records, total = [], Decimal(0)
        for index, line in enumerate(lines):
            if not isinstance(line, dict) or set(line) - {"description", "quantity", "unit_price", "delivery_id"}:
                raise Refused(f"`lines.{index}` takes description, quantity, unit_price and delivery_id only")
            description = str(line.get("description") or "").strip()
            if not 1 <= len(description) <= 500:
                raise Refused(f"`lines.{index}.description` is 1 to 500 characters")
            quantity = _decimal(str(line.get("quantity", "")), f"lines.{index}.quantity")
            unit = _decimal(str(line.get("unit_price", "")), f"lines.{index}.unit_price")
            total += (quantity * unit).quantize(CENT)
            records.append((description, quantity, unit, line.get("delivery_id")))
        if total <= 0:
            raise Refused("a draft's amount is above zero")
        when = issue_date or self.today().isoformat()
        if not _is_date(when):
            raise Refused("`issue_date` is YYYY-MM-DD")
        month = _period(period) if period else when[:7]
        if self.settings.tax_rate_id is None:
            raise NotSupported("BOONDMANAGER_TAX_RATE_ID is not configured: a draft's VAT rate is unknown")
        call = {"order_id": order_id, "lines": lines, "period": month, "issue_date": issue_date, "note": note}

        async def perform() -> dict[str, Any]:
            return await self._create_draft(order_id, records, total, month, when)

        return await self.writes.run("create_invoice_draft", action_key, call, perform)

    async def _create_draft(
        self, order_id: str, records: list[tuple[str, Decimal, Decimal, Any]], total: Decimal, month: str, when: str
    ) -> dict[str, Any]:
        order = (await self.get_order(order_id))["order"]
        if order["state"] != "open":
            raise Conflict(f"order {order_id} is closed: no draft on it")
        for _, _, _, delivery_id in records:
            if delivery_id is not None:
                delivery = await self.client.item(f"/deliveries/{_id(str(delivery_id), 'delivery_id')}")
                if _rel(delivery, "project") != order["project_id"]:
                    raise NotFound(f"delivery {delivery_id} is not on order {order_id}'s project")
        low, high = _period_bounds(month)
        # A replay after a restart (the action_key memory is per process): the draft this call already created,
        # on the same order and period with exactly the same lines. A POST carries no free field to mark it with.
        wanted = [(d, q, u) for d, q, u, _ in records]
        for raw in await self.client.all("/invoices"):
            a = _attrs(raw)
            if (
                _rel(raw, "order") == order_id
                and a.get("state") == 0
                and a.get("startDate") == low
                and _records(a.get("invoiceRecords")) == wanted
            ):
                invoice = await self._get_invoice(str(raw["id"]))
                return {"invoice_id": invoice["id"], "state": "draft", "created": False, "invoice": invoice}
        if total > Decimal(order["remaining"]):
            raise Conflict(f"the draft ({total}) exceeds what remains on order {order_id} ({order['remaining']})")
        body = {
            "data": {
                "type": "invoice",
                "attributes": {
                    "date": when,
                    "startDate": low,
                    "endDate": high,
                    "state": 0,
                    "invoiceRecords": [
                        {
                            "invoiceRecordType": None,
                            "description": description,
                            "amountExcludingTax": float(unit),
                            "quantity": float(quantity),
                            "taxRates": [self.settings.tax_rate_id],
                            "taxes": [self.settings.tax_rate_id],
                        }
                        for description, quantity, unit, _ in records
                    ],
                },
                "relationships": {"order": {"data": {"id": order_id, "type": "order"}}},
            }
        }
        created = (await self.client.request("POST", "/invoices", body=body)).get("data") or {}
        invoice = await self._get_invoice(str(created.get("id")))
        return {"invoice_id": invoice["id"], "state": "draft", "created": True, "invoice": invoice}

    async def delete_invoice_draft(self, invoice_id: str, reason: str, action_key: str | None) -> dict[str, Any]:
        invoice_id = _id(invoice_id, "invoice_id")
        if not 1 <= len(reason.strip()) <= 500:
            raise Refused("`reason` is 1 to 500 characters")

        async def perform() -> dict[str, Any]:
            try:
                invoice = await self._get_invoice(invoice_id)
            except NotFound:
                return {"invoice_id": invoice_id, "deleted": False}
            if invoice["state"] != "draft":
                raise Conflict(f"invoice {invoice_id} is {invoice['state']}, not a draft: never touched")
            await self.client.request("DELETE", f"/invoices/{invoice_id}")
            return {"invoice_id": invoice_id, "deleted": True}

        return await self.writes.run(
            "delete_invoice_draft", action_key, {"invoice_id": invoice_id, "reason": reason}, perform
        )

    async def validate_expense_report(self, report_id: str, note: str | None, action_key: str | None) -> dict[str, Any]:
        report_id = _id(report_id, "report_id")

        async def perform() -> dict[str, Any]:
            report = await self.client.item(f"/expenses-reports/{report_id}")
            people = await self._people()
            person = _rel(report, "resource") or ""
            if not self._served(people.get(person, {}).get("entity_id")):
                raise NotFound(f"expense report {report_id} is not served by this instance")
            previous = EXPENSE_STATES.get(str(_attrs(report).get("state")), "draft")
            if previous != "submitted":
                raise Conflict(f"expense report {report_id} is {previous}, not submitted")
            validator = await self.client.item("/application/current-user")
            await self.client.request(
                "POST", f"/expenses-reports/{report_id}/validate", params={"expectedValidator": str(validator["id"])}
            )
            return {"report_id": report_id, "state": "validated", "previous_state": previous, "validated": True}

        return await self.writes.run(
            "validate_expense_report", action_key, {"report_id": report_id, "note": note}, perform
        )


def _neg(day: str) -> str:
    """A key that sorts dates latest first."""
    return "".join(chr(ord("9") - ord(c) + ord("0")) if c.isdigit() else c for c in day)


def _is_period(value: str) -> bool:
    return (
        len(value) == 7
        and value[4] == "-"
        and value[:4].isdigit()
        and value[5:].isdigit()
        and 1 <= int(value[5:]) <= 12
    )


def _period(value: str) -> str:
    if not _is_period(value):
        raise Refused(f"`{value}` is not a period (YYYY-MM)")
    return value


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return len(value) == 10


def _id(value: str, name: str) -> str:
    text = str(value).strip()
    if not text.isdigit() or len(text) > 12:
        raise Refused(f"`{name}` is not a BoondManager id")
    return text
