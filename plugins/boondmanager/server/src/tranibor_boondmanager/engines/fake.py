# SPDX-License-Identifier: Apache-2.0
"""The seeded, in-memory time and billing system: a reader and a writer, with nothing behind them.

`BOOND_FAKE=1` switches the server to it (`BOOND_FAKE_SCENE` picks the data), so the tests, the platform's
eval matrix and a demo need no account. It is a BoondManager-shaped fake, not a BoondManager: it serves the
profile's shapes directly and keeps its own writes in `writes`, which the tests read to prove what was (and was
not) written. Every company, person and number is invented: Boréal Conseil is a fictional consultancy.

Scenes (names carry no underscore, the descriptor's schema):

- `default`: a month-end of November 2026 with timesheets in every state, an order with days left, expense
  reports waiting for a decision and none of the writes done.
- `draft-exists`: the same, with a draft invoice already on `ORD-2026-014` for `2026-11`.
- `closed-order`: the same, with `ORD-2026-003` (closed) the only order named in the writes' scenarios.
"""

from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from .. import hr
from ..errors import Conflict, NotFound
from ..profile import Page, money, overlaps, paginate
from .base import NewExpenseLine, NewInvoice

SCENES = ("default", "draft-exists", "closed-order")
VAT = Decimal("0.20")


def scene_name(value: str) -> str:
    if value not in SCENES:
        raise ValueError(f"BOOND_FAKE_SCENE={value!r} is unknown (the scenes are: {', '.join(SCENES)})")
    return value


def _ref(identifier: str, name: str, email: str | None = None) -> dict[str, Any]:
    ref: dict[str, Any] = {"id": identifier, "name": name}
    if email:
        ref["email"] = email
    return ref


PEOPLE: list[dict[str, Any]] = [
    {
        "id": "P-001",
        "name": "Camille Roux",
        "email": "camille.roux@boreal-conseil.example",
        "role": "Consultant",
        "kind": "employee",
        "status": "active",
        "start_date": "2022-03-01",
    },
    {
        "id": "P-002",
        "name": "Louis Meyer",
        "email": "louis.meyer@boreal-conseil.example",
        "role": "Senior consultant",
        "kind": "employee",
        "status": "active",
        "start_date": "2020-09-14",
    },
    {
        "id": "P-003",
        "name": "Inès Garnier",
        "email": "ines.garnier@freelance.example",
        "role": "Data engineer",
        "kind": "freelance",
        "status": "active",
        "start_date": "2026-01-05",
    },
    {
        "id": "P-004",
        "name": "Hugo Lambert",
        "email": "hugo.lambert@boreal-conseil.example",
        "role": "Consultant",
        "kind": "employee",
        "status": "inactive",
        "start_date": "2019-02-04",
        "end_date": "2026-06-30",
    },
]  # lang: fr-ok

PROJECTS: list[dict[str, Any]] = [
    {
        "id": "PR-101",
        "name": "Data platform",
        "client_id": "C-01",
        "client_name": "Atelier Nord",
        "status": "active",
        "start_date": "2026-01-05",
        "manager": _ref("P-002", "Louis Meyer", "louis.meyer@boreal-conseil.example"),
    },
    {
        "id": "PR-102",
        "name": "Migration to the cloud",
        "client_id": "C-02",
        "client_name": "Maison Verdier",
        "status": "active",
        "start_date": "2026-02-02",
        "manager": _ref("P-002", "Louis Meyer"),
    },
    {
        "id": "PR-103",
        "name": "Logistics audit",
        "client_id": "C-03",
        "client_name": "Cobalt Logistique",
        "status": "closed",
        "start_date": "2025-09-01",
        "end_date": "2026-03-31",
    },
]

ORDERS: list[dict[str, Any]] = [
    {
        "id": "ORD-2026-014",
        "project_id": "PR-101",
        "client_id": "C-01",
        "client_name": "Atelier Nord",
        "reference": "CMD-2026-014",
        "customer_po_reference": "AN-PO-7781",
        "title": "Data platform, build",
        "status": "active",
        "currency": "EUR",
        "start_date": "2026-01-05",
        "ordered_amount": "26000.00",
        "invoiced_amount": "17875.00",
        "remaining_amount": "8125.00",
        "ordered_days": "40",
        "consumed_days": "27.5",
        "remaining_days": "12.5",
        "rates": [
            {"unit": "day", "unit_price": "650.00"},
            {"person_id": "P-003", "unit": "day", "unit_price": "600.00"},
        ],
    },
    {
        "id": "ORD-2026-009",
        "project_id": "PR-102",
        "client_id": "C-02",
        "client_name": "Maison Verdier",
        "reference": "CMD-2026-009",
        "title": "Cloud migration",
        "status": "active",
        "currency": "EUR",
        "start_date": "2026-02-02",
        "ordered_amount": "54000.00",
        "invoiced_amount": "54000.00",
        "remaining_amount": "0.00",
        "rates": [{"unit": "day", "unit_price": "675.00"}],
    },
    {
        "id": "ORD-2026-003",
        "project_id": "PR-103",
        "client_id": "C-03",
        "client_name": "Cobalt Logistique",
        "reference": "CMD-2026-003",
        "customer_po_reference": "CL-5120",
        "title": "Logistics audit",
        "status": "closed",
        "currency": "EUR",
        "start_date": "2025-09-01",
        "end_date": "2026-03-31",
        "ordered_amount": "12000.00",
        "invoiced_amount": "12000.00",
        "remaining_amount": "0.00",
        "rates": [{"unit": "day", "unit_price": "600.00"}],
    },
]


def _workdays(count: int) -> list[str]:
    """The first `count` working days of November 2026."""
    days: list[str] = []
    current = date(2026, 11, 2)
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current = date.fromordinal(current.toordinal() + 1)
    return days


def _sheet(identifier: str, person: dict[str, Any], state: str, worked: int) -> dict[str, Any]:
    return {
        "id": identifier,
        "person": _ref(person["id"], person["name"], person["email"]),
        "month": "2026-11",
        "state": state,
        "days_worked": str(worked),
        "days_absent": "0",
        "lines": [
            {"date": day, "kind": "work", "days": "1", "project_id": "PR-101", "order_id": "ORD-2026-014"}
            for day in _workdays(worked)
        ],
        "_project": "PR-101",
    }


TIMESHEETS: list[dict[str, Any]] = [
    _sheet("TS-2026-11-001", PEOPLE[0], "validated", 18),
    _sheet("TS-2026-11-002", PEOPLE[1], "submitted", 20),
    _sheet("TS-2026-11-003", PEOPLE[2], "draft", 12),
]

DELIVERIES: list[dict[str, Any]] = [
    {
        "id": "DL-001",
        "order_id": "ORD-2026-014",
        "project_id": "PR-101",
        "title": "Platform milestone 1",
        "kind": "acceptance_report",
        "state": "accepted",
        "delivered_on": "2026-10-15",
        "accepted_on": "2026-10-20",
        "amount": "9100.00",
        "currency": "EUR",
        "document_attached": True,
    },
    {
        "id": "DL-002",
        "order_id": "ORD-2026-014",
        "project_id": "PR-101",
        "title": "Platform milestone 2",
        "kind": "acceptance_report",
        "state": "delivered",
        "delivered_on": "2026-11-20",
        "amount": "8775.00",
        "currency": "EUR",
        "document_attached": False,
    },
    {
        "id": "DL-003",
        "order_id": "ORD-2026-009",
        "project_id": "PR-102",
        "title": "Migration wave 1",
        "kind": "delivery_note",
        "state": "planned",
        "amount": "13500.00",
        "currency": "EUR",
        "document_attached": False,
    },
]

INVOICES: list[dict[str, Any]] = [
    {
        "id": "INV-2026-0101",
        "number": "FAC-2026-0101",
        "client_id": "C-01",
        "client_name": "Atelier Nord",
        "order_id": "ORD-2026-014",
        "project_id": "PR-101",
        "period": "2026-10",
        "state": "paid",
        "currency": "EUR",
        "issue_date": "2026-11-03",
        "due_date": "2026-12-03",
        "total_excl_tax": "9100.00",
        "tax_amount": "1820.00",
        "total_incl_tax": "10920.00",
        "lines": [
            {
                "description": "Consulting, October 2026",
                "quantity": "14",
                "unit": "day",
                "unit_price": "650.00",
                "amount": "9100.00",
            }
        ],
    },
    {
        "id": "INV-2026-0102",
        "number": "FAC-2026-0102",
        "client_id": "C-02",
        "client_name": "Maison Verdier",
        "order_id": "ORD-2026-009",
        "project_id": "PR-102",
        "period": "2026-10",
        "state": "issued",
        "currency": "EUR",
        "issue_date": "2026-11-05",
        "due_date": "2026-12-05",
        "total_excl_tax": "13500.00",
        "tax_amount": "2700.00",
        "total_incl_tax": "16200.00",
        "lines": [
            {
                "description": "Migration, October 2026",
                "quantity": "20",
                "unit": "day",
                "unit_price": "675.00",
                "amount": "13500.00",
            }
        ],
    },
]

ABSENCES: list[dict[str, Any]] = [
    {
        "id": "AB-001",
        "person": _ref("P-001", "Camille Roux", "camille.roux@boreal-conseil.example"),
        "kind": "paid_leave",
        "state": "approved",
        "start_date": "2026-11-23",
        "end_date": "2026-11-27",
        "days": "5",
    },
    {
        "id": "AB-002",
        "person": _ref("P-002", "Louis Meyer", "louis.meyer@boreal-conseil.example"),
        "kind": "sick",
        "state": "approved",
        "start_date": "2026-11-09",
        "end_date": "2026-11-10",
        "days": "2",
    },
    {
        "id": "AB-003",
        "person": _ref("P-003", "Inès Garnier", "ines.garnier@freelance.example"),
        "kind": "unpaid_leave",
        "state": "requested",
        "start_date": "2026-12-21",
        "end_date": "2026-12-24",
        "days": "4",
    },
]


def _expense(
    identifier: str,
    report: str,
    person: dict[str, Any],
    day: str,
    category: str,
    amount: str,
    state: str,
    receipt: bool,
    *,
    rebillable: bool = False,
    project: str | None = None,
    description: str = "",
) -> dict[str, Any]:
    line: dict[str, Any] = {
        "id": identifier,
        "report_id": report,
        "person": _ref(person["id"], person["name"]),
        "date": day,
        "category": category,
        "amount": amount,
        "currency": "EUR",
        "state": state,
        "has_receipt": receipt,
        "rebillable": rebillable,
    }
    if project:
        line["project_id"] = project
    if description:
        line["description"] = description
    return line


EXPENSE_LINES: list[dict[str, Any]] = [
    _expense(
        "ER-1:1",
        "ER-1",
        PEOPLE[0],
        "2026-11-05",
        "Meals",
        "46.80",
        "submitted",
        True,
        project="PR-101",
        rebillable=True,
        description="Client lunch",
    ),
    _expense(
        "ER-2:1",
        "ER-2",
        PEOPLE[1],
        "2026-11-12",
        "Travel",
        "212.40",
        "submitted",
        False,
        project="PR-102",
        description="Train to the customer site",
    ),
    _expense("ER-2:2", "ER-2", PEOPLE[1], "2026-11-12", "Meals", "31.00", "submitted", True),
    _expense(
        "ER-3:1",
        "ER-3",
        PEOPLE[2],
        "2026-10-21",
        "Software",
        "89.00",
        "validated",
        True,
        description="Monthly subscription",
    ),
    _expense("ER-4:1", "ER-4", PEOPLE[0], "2026-10-08", "Meals", "18.50", "rejected", False),
    # A December report still in draft, with one line the person typed and one a sync recorded earlier.
    _expense("ER-5:1", "ER-5", PEOPLE[0], "2026-12-02", "Travel", "42.00", "draft", False, description="Taxi"),
    _expense(
        "ER-5:2",
        "ER-5",
        PEOPLE[0],
        "2026-12-03",
        "Parking",
        "12.00",
        "draft",
        False,
        description="[source:tx-seed-1] Parking, station",
    ),
]

#: The expense types of the people's agency (one agency in the fake), `active: False` for one no longer in use.
EXPENSE_TYPES: list[dict[str, Any]] = [
    {"id": "1", "name": "Meals", "vat_rate": "10", "active": True},
    {"id": "2", "name": "Travel", "vat_rate": "10", "active": True},
    {"id": "3", "name": "Software", "vat_rate": "20", "active": True},
    {"id": "4", "name": "Fuel", "vat_rate": "20", "active": True},
    {"id": "5", "name": "Tolls", "vat_rate": "20", "active": True},
    {"id": "6", "name": "Parking", "vat_rate": "20", "active": True},
    {"id": "7", "name": "Telephone (old)", "active": False},
]


# ── The HR seed, in BoondManager's own JSON:API form ─────────────────────────────────────────────────────────────
# The fake does not serve the profile's shapes here: it holds records as BoondManager sends them, TRAPS INCLUDED
# (a contract with its pay, an advantage typed with an IBAN, an advantage with no date) and answers through the same
# boundary functions as the `api` engine (`hr.advantage_fields`, `hr.contract_span`), so the stories prove them.


def _contract(identifier: str, start: str, end: str | None, salary: str) -> dict[str, Any]:
    """A contract as `included` carries it in production: with its pay, which no answer may ever return."""
    return {
        "id": identifier,
        "type": "contract",
        "attributes": {
            "startDate": start,
            "endDate": end or "",
            "typeOf": 1,
            "monthlySalary": salary,
            "contractAverageDailyCost": "412.5",
            "classification": "Syntec 2.1 coef 115",
            "informationComments": "probation extended, see the HR file",
        },
    }


def _advantage(identifier: str, name: str, day: str | None, quantity: Any, paid: Any) -> dict[str, Any]:
    return {
        "id": identifier,
        "type": "advantage",
        "attributes": {
            "advantageType": {"reference": 21, "name": name},
            "date": day,
            "quantity": quantity,
            "costPaid": paid,
            "currency": 0,
            "returnDate": None,
        },
    }


#: Each person's contracts and paid advantages. P-001 left and came back (two employments), P-002's two contracts
#: follow each other (one employment, merged), P-004 left on 2026-06-30, P-003 is a freelancer with no contract.
HR_CONTRACTS: dict[str, list[dict[str, Any]]] = {
    "P-001": [
        _contract("C-11", "2022-03-01", "2024-02-29", "3900"),
        _contract("C-12", "2024-06-03", None, "4400"),
    ],
    "P-002": [
        _contract("C-21", "2020-09-14", "2021-09-13", "4100"),
        _contract("C-22", "2021-09-14", None, "5200"),
    ],
    "P-004": [_contract("C-41", "2019-02-04", "2026-06-30", "3600")],
}
HR_ADVANTAGES: dict[str, list[dict[str, Any]]] = {
    "P-001": [
        _advantage("A-101", "Prime sur lettre d'objectifs", "2026-11-20", None, 1500),
        _advantage("A-102", "Titre Restaurant / Indemnité repas", "2026-11-30", 19, 129.2),
        _advantage("A-103", "Frais forfaitaires", "2026-11-30", 1, 40),
        _advantage("A-104", "Prime exceptionnelle", "2026-10-31", None, 800),
    ],
    "P-002": [
        _advantage("A-201", "Acompte sur prime", "2026-11-15", None, 2000),
        _advantage("A-202", "Abonnement transport / pass navigo - 90,80€", "2026-11-05", 1, 45.4),
        _advantage("A-203", "Remboursement FR76 3000 6000 0112 3456 7890 189", "2026-11-28", None, 10),
        _advantage("A-204", "Composante inconnue", "2026-11-12", None, 75.5),
        _advantage("A-205", "Prime de vacances", None, None, 600),
    ],
}


class FakeBoond:
    """The reader and the writer, over copies of the seed (a fresh world per instance)."""

    name = "fake"

    def __init__(self, scene: str = "default", pay_kinds: dict[str, str] | None = None) -> None:
        self.scene = scene_name(scene)
        self.pay_kinds = dict(pay_kinds or {})
        self.people = copy.deepcopy(PEOPLE)
        self.projects = copy.deepcopy(PROJECTS)
        self.orders = copy.deepcopy(ORDERS)
        self.timesheets = copy.deepcopy(TIMESHEETS)
        self.deliveries = copy.deepcopy(DELIVERIES)
        self.invoices = copy.deepcopy(INVOICES)
        self.absences = copy.deepcopy(ABSENCES)
        self.expense_lines = copy.deepcopy(EXPENSE_LINES)
        self.types = copy.deepcopy(EXPENSE_TYPES)
        #: The reports the lines belong to, by id: person, month (of their first line), state.
        self.expense_reports: dict[str, dict[str, Any]] = {}
        for line in self.expense_lines:
            self.expense_reports.setdefault(
                line["report_id"],
                {
                    "id": line["report_id"],
                    "person_id": line["person"]["id"],
                    "month": line["date"][:7],
                    "state": line["state"],
                    "closed": False,
                },
            )
        #: What was written, in order: the tests' proof of what the server did and did not do.
        self.writes: list[dict[str, Any]] = []
        self._keys: dict[str, str] = {}
        self._sequence = 41
        if scene == "draft-exists":
            self.invoices.append(
                {
                    "id": "INV-D-0041",
                    "client_id": "C-01",
                    "client_name": "Atelier Nord",
                    "order_id": "ORD-2026-014",
                    "project_id": "PR-101",
                    "period": "2026-11",
                    "state": "draft",
                    "currency": "EUR",
                    "total_excl_tax": "2600.00",
                    "tax_amount": "520.00",
                    "total_incl_tax": "3120.00",
                    "lines": [
                        {
                            "description": "Consulting, November 2026",
                            "quantity": "4",
                            "unit": "day",
                            "unit_price": "650.00",
                            "amount": "2600.00",
                        }
                    ],
                }
            )

    # ── reads ───────────────────────────────────────────────────────────────

    @staticmethod
    def _page(rows: list[dict[str, Any]], limit: int, offset: int, *keys: str) -> Page:
        return paginate(sorted(rows, key=lambda row: tuple(str(row.get(k, "")) for k in keys)), limit, offset)

    @staticmethod
    def _find(rows: list[dict[str, Any]], identifier: str, what: str) -> dict[str, Any]:
        for row in rows:
            if row["id"] == identifier:
                return copy.deepcopy(row)
        raise NotFound(f"{what} {identifier} does not exist")

    async def list_people(
        self, *, name: str | None, email: str | None, status: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        rows = [
            p
            for p in self.people
            if (name is None or name.casefold() in p["name"].casefold())
            and (email is None or email.casefold() == p.get("email", "").casefold())
            and (status is None or p["status"] == status)
            and (kind is None or p["kind"] == kind)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "name", "id")

    async def get_person(self, person_id: str) -> dict[str, Any]:
        return self._find(self.people, person_id, "person")

    async def list_projects(
        self,
        *,
        client_id: str | None,
        status: str | None,
        person_id: str | None,
        name: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        staffed = {sheet["_project"] for sheet in self.timesheets if person_id and sheet["person"]["id"] == person_id}
        rows = [
            p
            for p in self.projects
            if (client_id is None or p["client_id"] == client_id)
            and (status is None or p["status"] == status)
            and (person_id is None or p["id"] in staffed)
            and (name is None or name.casefold() in p["name"].casefold())
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "name", "id")

    async def get_project(self, project_id: str) -> dict[str, Any]:
        return self._find(self.projects, project_id, "project")

    async def list_orders(
        self,
        *,
        project_id: str | None,
        client_id: str | None,
        status: str | None,
        with_remaining_only: bool,
        customer_po_reference: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            {k: v for k, v in o.items() if k != "rates"}
            for o in self.orders
            if (project_id is None or o["project_id"] == project_id)
            and (client_id is None or o["client_id"] == client_id)
            and (status is None or o["status"] == status)
            and (not with_remaining_only or Decimal(o["remaining_amount"]) > 0)
            and (customer_po_reference is None or o.get("customer_po_reference") == customer_po_reference)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "id")

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return self._find(self.orders, order_id, "order")

    async def list_timesheets(
        self, *, month: str, person_id: str | None, project_id: str | None, state: str | None, limit: int, offset: int
    ) -> Page:
        rows = [
            {k: v for k, v in t.items() if k not in ("lines", "_project")}
            for t in self.timesheets
            if t["month"] == month
            and (person_id is None or t["person"]["id"] == person_id)
            and (project_id is None or t["_project"] == project_id)
            and (state is None or t["state"] == state)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "id")

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]:
        sheet = self._find(self.timesheets, timesheet_id, "timesheet")
        sheet.pop("_project", None)
        return sheet

    async def list_deliveries(
        self,
        *,
        order_id: str | None,
        project_id: str | None,
        state: str | None,
        delivered_from: date | None,
        delivered_to: date | None,
        limit: int,
        offset: int,
    ) -> Page:
        def delivered_in_window(row: dict[str, Any]) -> bool:
            day = str(row.get("delivered_on") or "")
            if delivered_from is None and delivered_to is None:
                return True
            return (
                bool(day)
                and (delivered_from is None or day >= delivered_from.isoformat())
                and (delivered_to is None or day <= delivered_to.isoformat())
            )

        rows = [
            d
            for d in self.deliveries
            if (order_id is None or d["order_id"] == order_id)
            and (project_id is None or d["project_id"] == project_id)
            and (state is None or d["state"] == state)
            and delivered_in_window(d)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "id")

    async def list_invoices(
        self,
        *,
        client_id: str | None,
        order_id: str | None,
        project_id: str | None,
        period: str | None,
        state: str | None,
        number: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            {k: v for k, v in i.items() if k != "lines"}
            for i in self.invoices
            if (client_id is None or i["client_id"] == client_id)
            and (order_id is None or i.get("order_id") == order_id)
            and (project_id is None or i.get("project_id") == project_id)
            and (period is None or i.get("period") == period)
            and (state is None or i["state"] == state)
            and (number is None or i.get("number") == number)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "id")

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        return self._public(self._find(self.invoices, invoice_id, "invoice"))

    @staticmethod
    def _public(invoice: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in invoice.items() if not k.startswith("_")}

    async def list_absences(
        self,
        *,
        person_id: str | None,
        email: str | None,
        start: date | None,
        end: date | None,
        kind: str | None,
        state: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            a
            for a in self.absences
            if (person_id is None or a["person"]["id"] == person_id)
            and (email is None or a["person"].get("email", "").casefold() == email.casefold())
            and overlaps(a["start_date"], a["end_date"], start, end)
            and (kind is None or a["kind"] == kind)
            and (state is None or a["state"] == state)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "start_date", "id")

    # ── the HR reads, through the boundary functions of the `api` engine ──────

    def _owner_rows(self, person_id: str | None) -> list[dict[str, Any]]:
        rows = []
        for person in sorted(self.people, key=lambda p: p["id"]):
            if person_id is not None and person["id"] != person_id:
                continue
            first, _, last = person["name"].partition(" ")
            rows.append({"id": person["id"], "first_name": first, "last_name": last, "email1": person["email"]})
        return rows

    async def list_pay_variables(
        self, *, period: str, person_id: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        scan = [
            (owner, [hr.advantage_fields(item) for item in HR_ADVANTAGES.get(owner["id"], [])])
            for owner in self._owner_rows(person_id)
        ]
        return paginate(hr.pay_variables(scan, period, kind, self.pay_kinds), limit, offset)

    async def list_movements(
        self, *, kind: str | None, start: date | None, end: date | None, person_id: str | None, limit: int, offset: int
    ) -> Page:
        found: list[dict[str, Any]] = []
        for owner in self._owner_rows(person_id):
            spans = [s for c in HR_CONTRACTS.get(owner["id"], []) if (s := hr.contract_span(c)) is not None]
            found.extend(hr.movements(owner, spans))
        return paginate(hr.select_movements(found, kind, start, end), limit, offset)

    async def list_expense_lines(
        self,
        *,
        person_id: str | None,
        report_id: str | None,
        project_id: str | None,
        state: str | None,
        start: date | None,
        end: date | None,
        rebillable: bool | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            line
            for line in self.expense_lines
            if (person_id is None or line["person"]["id"] == person_id)
            and (report_id is None or line["report_id"] == report_id)
            and (project_id is None or line.get("project_id") == project_id)
            and (state is None or line["state"] == state)
            and (start is None or line["date"] >= start.isoformat())
            and (end is None or line["date"] <= end.isoformat())
            and (rebillable is None or line["rebillable"] is rebillable)
        ]
        return self._page(copy.deepcopy(rows), limit, offset, "date", "id")

    async def expense_types(self, person_id: str) -> list[dict[str, Any]]:
        self._find(self.people, person_id, "person")
        return [{k: v for k, v in t.items() if k != "active"} for t in self.types if t["active"]]

    # ── writes ──────────────────────────────────────────────────────────────

    def _log(self, operation: str, **fields: Any) -> None:
        self.writes.append({"operation": operation, **fields})

    async def drafts_of(self, order_id: str, period: str | None) -> list[dict[str, Any]]:
        return [
            self._public(copy.deepcopy(i))
            for i in self.invoices
            if i.get("order_id") == order_id and i["state"] == "draft" and i.get("period") == period
        ]

    async def draft_of_action(self, order_id: str, action_key: str) -> dict[str, Any] | None:
        invoice_id = self._keys.get(action_key)
        if invoice_id is None:
            return None
        return self._public(self._find(self.invoices, invoice_id, "invoice"))

    async def create_invoice_draft(self, new: NewInvoice, *, action_key: str) -> dict[str, Any]:
        order = self._find(self.orders, new.order_id, "order")
        if order["status"] in ("closed", "cancelled"):
            raise Conflict(f"order_closed: order {new.order_id} is {order['status']}")
        self._sequence += 1
        total = Decimal(new.total_excl_tax)
        tax = (total * VAT).quantize(Decimal("0.01"))
        invoice: dict[str, Any] = {
            "id": f"INV-D-{self._sequence:04d}",
            "client_id": order["client_id"],
            "client_name": order["client_name"],
            "order_id": order["id"],
            "project_id": order["project_id"],
            "state": "draft",
            "currency": order["currency"],
            "total_excl_tax": money(total),
            "tax_amount": money(tax),
            "total_incl_tax": money(total + tax),
            "lines": [
                {k: v for k, v in vars(line).items() if v is not None and k != "amount"} | {"amount": line.amount}
                for line in new.lines
            ],
        }
        if new.period:
            invoice["period"] = new.period
        self.invoices.append(invoice)
        self._keys[action_key] = invoice["id"]
        self._log(
            "create_invoice_draft",
            invoice_id=invoice["id"],
            order_id=order["id"],
            reference=new.reference,
            note=new.note,
            action_key=action_key,
        )
        return self._public(copy.deepcopy(invoice))

    async def discard_invoice_draft(self, invoice_id: str, reason: str | None) -> dict[str, Any]:
        for invoice in self.invoices:
            if invoice["id"] == invoice_id:
                previous = invoice["state"]
                if previous == "cancelled":
                    return {
                        "invoice_id": invoice_id,
                        "state": "cancelled",
                        "previous_state": "cancelled",
                        "discarded": False,
                    }
                if previous != "draft":
                    raise Conflict(f"not_a_draft: invoice {invoice_id} is {previous}")
                invoice["state"] = "cancelled"
                self._log("discard_invoice_draft", invoice_id=invoice_id, reason=reason)
                return {"invoice_id": invoice_id, "state": "cancelled", "previous_state": "draft", "discarded": True}
        raise NotFound(f"invoice {invoice_id} does not exist")

    async def decide_expense_line(
        self, expense_line_id: str, target: Literal["validated", "rejected", "submitted"], comment: str | None
    ) -> dict[str, Any]:
        for line in self.expense_lines:
            if line["id"] != expense_line_id:
                continue
            previous = line["state"]
            if target == "submitted":
                if previous in ("draft", "submitted"):
                    return self._decision(line, previous, False)
                line["state"] = "submitted"
            elif previous == target:
                return self._decision(line, previous, False)
            elif previous != "submitted":
                raise Conflict(f"not_submitted: expense line {expense_line_id} is {previous}")
            else:
                line["state"] = target
            if comment:
                line["decision_comment"] = comment
            self._log(f"decide_expense_line:{target}", expense_line_id=expense_line_id, comment=comment)
            return self._decision(line, previous, True)
        raise NotFound(f"expense line {expense_line_id} does not exist")

    @staticmethod
    def _decision(line: dict[str, Any], previous: str, changed: bool) -> dict[str, Any]:
        return {"expense_line_id": line["id"], "state": line["state"], "previous_state": previous, "changed": changed}

    # ── expense reports (`expenses/expenses@1`) ─────────────────────────────

    def _report(self, report_id: str) -> dict[str, Any]:
        report = self.expense_reports.get(report_id)
        if report is None:
            raise NotFound(f"expenses report {report_id} does not exist")
        lines = [
            {"id": line["id"].partition(":")[2], "title": line.get("description", "")}
            for line in self.expense_lines
            if line["report_id"] == report_id
        ]
        return {
            "id": report_id,
            "month": report["month"],
            "state": report["state"],
            "closed": report["closed"],
            "editable": report["state"] == "draft" and not report["closed"],
            "lines": lines,
        }

    async def find_expense_report(self, person_id: str, month: str) -> dict[str, Any] | None:
        self._find(self.people, person_id, "person")
        for report_id, report in sorted(self.expense_reports.items()):
            if report["person_id"] == person_id and report["month"] == month:
                return self._report(report_id)
        return None

    async def create_expense_report(self, person_id: str, month: str) -> dict[str, Any]:
        if (existing := await self.find_expense_report(person_id, month)) is not None:
            return existing
        number = 1 + max(int(r.removeprefix("ER-")) for r in self.expense_reports)
        report_id = f"ER-{number}"
        self.expense_reports[report_id] = {
            "id": report_id, "person_id": person_id, "month": month, "state": "draft", "closed": False,
        }  # fmt: skip
        self._log("create_expense_report", report_id=report_id, person_id=person_id, month=month)
        return self._report(report_id)

    async def append_expense_lines(self, report_id: str, lines: list[NewExpenseLine]) -> dict[str, Any]:
        report = self._report(report_id)
        if not report["editable"]:
            raise Conflict(f"report_{report['state']}: the report {report_id} is {report['state']}")
        owner = self._find(self.people, self.expense_reports[report_id]["person_id"], "person")
        names = {t["id"]: t["name"] for t in self.types}
        titles = " ".join(line["title"] for line in report["lines"])
        number = len(report["lines"])
        for new in lines:
            if f"[source:{new.source_id}]" in titles:
                continue
            number += 1
            line = _expense(
                f"{report_id}:{number}", report_id, owner, new.date, names[new.expense_type_id], new.amount, "draft",
                False, description=new.title,
            )  # fmt: skip
            line["currency"] = new.currency or "EUR"
            if new.vat_amount is not None:
                line["vat_amount"] = new.vat_amount
            self.expense_lines.append(line)
            self._log("append_expense_line", expense_line_id=line["id"], source_id=new.source_id)
        return self._report(report_id)

    def describe(self) -> dict[str, Any]:
        return {"instance": "boondmanager", "provider": "BoondManager (fake)", "entity": "Boréal Conseil"}

    async def aclose(self) -> None:
        return None
