# SPDX-License-Identifier: Apache-2.0
"""`crm/crm@1` on a seeded fake: the clients of the time-billing fake (Atelier Nord, Maison Verdier, Cobalt
Logistique), their contacts, opportunities and activities. Every name, e-mail and amount is invented. The records are
already in the profile's shapes; `writes` is the tests' proof of what was logged and deleted.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any

from ..errors import Conflict, NotFound, Refused
from ..profile import Page, paginate

_OWNER = {"id": "P-002", "name": "Louis Meyer", "email": "louis.meyer@boreal-conseil.example"}

COMPANIES: list[dict[str, Any]] = [
    {
        "id": "C-01",
        "name": "Atelier Nord",
        "status": {"code": "1", "label": "Client"},
        "city": "Lille",
        "country": "France",
        "owner": _OWNER,
        "updated_on": "2026-11-20",
    },
    {
        "id": "C-02",
        "name": "Maison Verdier",
        "status": {"code": "1", "label": "Client"},
        "city": "Nantes",
        "country": "France",
        "owner": _OWNER,
        "updated_on": "2026-10-02",
    },
    {
        "id": "C-03",
        "name": "Cobalt Logistique",
        "status": {"code": "0", "label": "Prospect"},
        "city": "Lyon",
        "country": "France",
        "website": "https://cobalt-logistique.example",
        "updated_on": "2026-12-01",
    },
]

CONTACTS: list[dict[str, Any]] = [
    {
        "id": "K-01",
        "name": "Inès Garnier",
        "first_name": "Inès",
        "last_name": "Garnier",
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "job_title": "Head of purchasing",
        "department": "Purchasing",
        "email": "ines.garnier@atelier-nord.example",
        "status": {"code": "1", "label": "Client"},
        "owner": _OWNER,
        "updated_on": "2026-11-18",
    },
    {
        "id": "K-02",
        "name": "Hugo Lambert",
        "first_name": "Hugo",
        "last_name": "Lambert",
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "job_title": "CTO",
        "email": "hugo.lambert@atelier-nord.example",
        "status": {"code": "1", "label": "Client"},
        "owner": _OWNER,
        "updated_on": "2026-09-30",
    },
    {
        "id": "K-03",
        "name": "Sarah Benali",
        "first_name": "Sarah",
        "last_name": "Benali",
        "company": {"id": "C-03", "name": "Cobalt Logistique"},
        "job_title": "Data director",
        "email": "sarah.benali@cobalt-logistique.example",
        "status": {"code": "0", "label": "Prospect"},
        "updated_on": "2026-12-01",
    },
]

OPPORTUNITIES: list[dict[str, Any]] = [
    {
        "id": "O-04",
        "reference": "AO-2026-004",
        "title": "Data platform audit",
        "company": {"id": "C-03", "name": "Cobalt Logistique"},
        "contact": {"id": "K-03", "name": "Sarah Benali"},
        "stage": {"code": "4", "label": "Proposal sent"},
        "outcome": "open",
        "estimated_amount": {"amount": "48000.00", "currency": "EUR"},
        "weighted_amount": {"amount": "24000.00", "currency": "EUR"},
        "created_on": "2026-11-28",
        "owner": _OWNER,
        "description": "Four-week audit of the data platform, then a roadmap.",
    },
    {
        "id": "O-03",
        "reference": "AO-2026-003",
        "title": "Second team for the ERP rollout",
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "contact": {"id": "K-02", "name": "Hugo Lambert"},
        "stage": {"code": "9", "label": "Postponed"},
        "outcome": "abandoned",
        "created_on": "2026-10-14",
        "owner": _OWNER,
    },
    {
        "id": "O-02",
        "reference": "AO-2026-002",
        "title": "Warehouse forecasting",
        "company": {"id": "C-02", "name": "Maison Verdier"},
        "stage": {"code": "2", "label": "Lost"},
        "outcome": "lost",
        "estimated_amount": {"amount": "30000.00", "currency": "EUR"},
        "created_on": "2026-06-03",
        "owner": _OWNER,
    },
    {
        "id": "O-01",
        "reference": "AO-2026-001",
        "title": "ERP rollout",
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "contact": {"id": "K-01", "name": "Inès Garnier"},
        "stage": {"code": "1", "label": "Won"},
        "outcome": "won",
        "estimated_amount": {"amount": "120000.00", "currency": "EUR"},
        "weighted_amount": {"amount": "120000.00", "currency": "EUR"},
        "start_date": "2026-02-02",
        "created_on": "2026-01-12",
        "owner": _OWNER,
    },
]

ACTIVITY_TYPES: dict[str, list[dict[str, str]]] = {
    "contact": [
        {"id": "61", "label": "Call or e-mail"},
        {"id": "62", "label": "Follow-up meeting"},
        {"id": "63", "label": "Meeting report"},
    ],
    "opportunity": [
        {"id": "71", "label": "Proposal sent"},
        {"id": "72", "label": "Client presentation"},
    ],
}

ACTIVITIES: list[dict[str, Any]] = [
    {
        "id": "A-105",
        "date": "2026-12-02",
        "type": {"code": "71", "label": "Proposal sent"},
        "about": {"kind": "opportunity", "id": "O-04"},
        "company": {"id": "C-03", "name": "Cobalt Logistique"},
        "title": "Proposal",
        "text": "Proposal sent, answer expected mid-December.",
        "author": _OWNER,
    },
    {
        "id": "A-104",
        "date": "2026-11-27",
        "type": {"code": "62", "label": "Follow-up meeting"},
        "about": {"kind": "contact", "id": "K-03"},
        "company": {"id": "C-03", "name": "Cobalt Logistique"},
        "text": "First meeting: three data teams, no shared platform.",
        "author": _OWNER,
    },
    {
        "id": "A-103",
        "date": "2026-11-18",
        "type": {"code": "63", "label": "Meeting report"},
        "about": {"kind": "contact", "id": "K-01"},
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "title": "Quarterly review",
        "text": "Satisfied with the ERP team; asks about a second team in Q1.",
        "author": _OWNER,
    },
    {
        "id": "A-102",
        "date": "2026-10-14",
        "type": {"code": "61", "label": "Call or e-mail"},
        "about": {"kind": "contact", "id": "K-02"},
        "company": {"id": "C-01", "name": "Atelier Nord"},
        "text": "Second team postponed to next year.",
        "author": _OWNER,
    },
]


class FakeCrm:
    name = "fake"

    def __init__(self) -> None:
        self.companies = copy.deepcopy(COMPANIES)
        self.contacts = copy.deepcopy(CONTACTS)
        self.opportunities = copy.deepcopy(OPPORTUNITIES)
        self.activities = copy.deepcopy(ACTIVITIES)
        self.writes: list[dict[str, Any]] = []
        self._keys: dict[str, str] = {}
        self._sequence = 200

    @staticmethod
    def _find(rows: list[dict[str, Any]], identifier: str, what: str) -> dict[str, Any]:
        for row in rows:
            if row["id"] == identifier:
                return copy.deepcopy(row)
        raise NotFound(f"{what} {identifier} does not exist")

    async def list_companies(self, *, name: str | None, status_code: str | None, limit: int, offset: int) -> Page:
        rows = [
            c
            for c in self.companies
            if (name is None or name.casefold() in c["name"].casefold())
            and (status_code is None or c.get("status", {}).get("code") == status_code)
        ]
        rows.sort(key=lambda c: (c["name"].casefold(), c["id"]))
        return paginate(copy.deepcopy(rows), limit, offset)

    async def get_company(self, company_id: str) -> dict[str, Any]:
        return self._find(self.companies, company_id, "company")

    async def list_contacts(
        self,
        *,
        company_id: str | None,
        name: str | None,
        email: str | None,
        status_code: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            c
            for c in self.contacts
            if (company_id is None or c.get("company", {}).get("id") == company_id)
            and (name is None or name.casefold() in c["name"].casefold())
            and (email is None or email.casefold() == c.get("email", "").casefold())
            and (status_code is None or c.get("status", {}).get("code") == status_code)
        ]
        return paginate(copy.deepcopy(rows), limit, offset)

    async def get_contact(self, contact_id: str) -> dict[str, Any]:
        return self._find(self.contacts, contact_id, "contact")

    async def list_opportunities(
        self,
        *,
        company_id: str | None,
        contact_id: str | None,
        outcome: str | None,
        start: date | None,
        end: date | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            {k: v for k, v in o.items() if k != "description"}
            for o in self.opportunities
            if (company_id is None or o.get("company", {}).get("id") == company_id)
            and (contact_id is None or o.get("contact", {}).get("id") == contact_id)
            and (outcome is None or o["outcome"] == outcome)
            and (start is None or o["created_on"] >= start.isoformat())
            and (end is None or o["created_on"] <= end.isoformat())
        ]
        rows.sort(key=lambda o: (o["created_on"], o["id"]), reverse=True)
        return paginate(copy.deepcopy(rows), limit, offset)

    async def get_opportunity(self, opportunity_id: str) -> dict[str, Any]:
        return self._find(self.opportunities, opportunity_id, "opportunity")

    async def list_activity_types(self, *, about: str, limit: int, offset: int) -> Page:
        return paginate(copy.deepcopy(ACTIVITY_TYPES[about]), limit, offset)

    def _in_scope(self, activity: dict[str, Any], scope: tuple[str, str]) -> bool:
        kind, identifier = scope
        if kind == "company":
            return bool(activity.get("company", {}).get("id") == identifier)
        return bool(activity["about"] == {"kind": kind, "id": identifier})

    async def list_activities(
        self,
        *,
        scope: tuple[str, str],
        start: date | None,
        end: date | None,
        type_id: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = [
            a
            for a in self.activities
            if self._in_scope(a, scope)
            and (start is None or a["date"] >= start.isoformat())
            and (end is None or a["date"] <= end.isoformat())
            and (type_id is None or a["type"]["code"] == type_id)
        ]
        rows.sort(key=lambda a: (a["date"], a["id"]), reverse=True)
        return paginate(copy.deepcopy(rows), limit, offset)

    async def activity_of_action(self, about: str, about_id: str, action_key: str) -> dict[str, Any] | None:
        identifier = self._keys.get(action_key)
        found = next((a for a in self.activities if a["id"] == identifier), None)
        return copy.deepcopy(found) if found and found["about"] == {"kind": about, "id": about_id} else None

    async def log_activity(
        self,
        *,
        about: str,
        about_id: str,
        type_id: str,
        day: date,
        title: str | None,
        text: str,
        action_key: str,
    ) -> dict[str, Any]:
        kinds = {t["id"]: t["label"] for t in ACTIVITY_TYPES[about]}
        if type_id not in kinds:
            raise Refused(f"unknown_type: {type_id} is not a kind of activity on a {about} (known: {sorted(kinds)})")
        record = self._find(self.contacts if about == "contact" else self.opportunities, about_id, about)
        self._sequence += 1
        activity: dict[str, Any] = {
            "id": f"A-{self._sequence}",
            "date": day.isoformat(),
            "type": {"code": type_id, "label": kinds[type_id]},
            "about": {"kind": about, "id": about_id},
            "text": text,
            "author": {"id": "P-002", "name": "Louis Meyer", "email": "louis.meyer@boreal-conseil.example"},
        }
        if record.get("company"):
            activity["company"] = record["company"]
        if title:
            activity["title"] = title
        self.activities.append(activity)
        self._keys[action_key] = activity["id"]
        self.writes.append({"action": "log_activity", "activity_id": activity["id"], "about": about})
        return copy.deepcopy(activity)

    async def delete_activity(self, activity_id: str) -> dict[str, Any]:
        found = next((a for a in self.activities if a["id"] == activity_id), None)
        if found is None:
            return {"activity_id": activity_id, "deleted": False}
        if activity_id not in self._keys.values():
            raise Conflict(
                f"not_logged_here: activity {activity_id} was logged by a person in the CRM, not by this platform; "
                "nothing was deleted"
            )
        self.activities.remove(found)
        self.writes.append({"action": "delete_activity", "activity_id": activity_id})
        return {"activity_id": activity_id, "deleted": True}
