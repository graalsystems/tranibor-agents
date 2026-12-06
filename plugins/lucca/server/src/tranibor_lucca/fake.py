# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Lucca account, served as an `httpx` transport (`LUCCA_FAKE=1`).

It answers the calls the server makes, the way Lucca documents them: the token endpoint (client credentials), the
Lucca API's legal entities, employees (with `include=embedded`) and employments (`Api-Version` required, `limit` and
an opaque `page`, `links.next`), and the legacy Absences API's half-day leaves (`lucca application=<key>`,
`paging`, `date=between,…`, an owner bound required). It records every request in `calls`.

The firm is invented: **Boréal Conseil**, a French company and its Belgian subsidiary. The month of the scene is
December 2026: a paid leave, a sick leave (with a comment the server must never return), a half-day leave taken in
the afternoon, one ending at noon, a leave started in November, a cancelled one; an upcoming arrival, a departure,
and a change of contract that is neither. The raw records carry what the profile leaves out (birth day, phone,
employee number, a medical comment), so the tests prove the server drops it.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import parse_qs

import httpx

from .config import API_VERSION, FAKE_URL, TOKEN_URL

HOST = httpx.URL(FAKE_URL).host
TOKEN_HOST = httpx.URL(TOKEN_URL).host
CLIENT_ID, CLIENT_SECRET, API_KEY = "fake-client", "fake-client-secret", "fake-api-key"

ENTITIES = [
    {"id": "1", "legalName": "Boréal Conseil SAS", "countryCode": "FRA", "isArchived": False},
    {"id": "2", "legalName": "Boréal Conseil Belgique SRL", "countryCode": "BEL", "isArchived": False},
    {"id": "3", "legalName": "Boréal Études (dissoute)", "countryCode": "FRA", "isArchived": True},
]
DEPARTMENTS = {"11": "Delivery", "12": "Sales", "13": "Direction"}
#: id, given, family, status, entity, department, job title, manager, employments [(id, start, end)].
_PEOPLE: list[tuple[str, str, str, str, str, str, str, str | None, list[tuple[str, str, str | None]]]] = [
    ("101", "Camille", "Martin", "active", "1", "11", "Consultante senior", "104", [("201", "2022-03-01", None)]),
    ("102", "Hugo", "Lefèvre", "active", "1", "11", "Consultant", "104", [("202", "2024-09-02", "2026-12-18")]),
    ("103", "Inès", "Dubois", "active", "2", "12", "Account manager", "104", [("203", "2023-01-09", None)]),
    ("104", "Paul", "Girard", "active", "1", "13", "Directeur des opérations", None, [("204", "2019-06-01", None)]),
    ("105", "Sofia", "Peeters", "upcoming", "2", "11", "Data engineer", "103", [("205", "2026-12-14", None)]),
    ("106", "Lucas", "Bernard", "deactivated", "1", "11", "Consultant", "104", [("206", "2021-02-01", "2026-10-31")]),
    (
        "107", "Emma", "Roux", "active", "1", "11", "Consultante", "101",
        [("207", "2026-06-01", "2026-11-30"), ("208", "2026-12-01", None)],
    ),
]  # fmt: skip
LEAVE_ACCOUNTS = {
    "1": "Congés payés 2026",
    "2": "Arrêt maladie",
    "3": "Congé sans solde",
    "4": "RTT",
    "5": "Congé paternité",
}
#: period id, owner, account, confirmed, active, half-days [(date, isAM)], comment.
_PERIODS: list[tuple[str, str, str, bool, bool, list[tuple[str, bool]], str]] = [
    ("501", "101", "1", True, True, [(f"2026-12-{d}", am) for d in (21, 22, 23, 24) for am in (True, False)], ""),
    ("502", "102", "2", True, True, [(f"2026-12-0{d}", am) for d in (7, 8) for am in (True, False)], "grippe, certificat"),
    ("503", "103", "4", False, True, [("2026-12-11", False)], ""),
    ("504", "104", "1", True, True, [(d, am) for d in ("2026-11-30", "2026-12-01", "2026-12-02") for am in (True, False)], ""),
    ("505", "107", "1", True, False, [("2026-12-15", True), ("2026-12-15", False)], ""),
    ("506", "101", "3", True, True, [("2026-12-28", True)], ""),
]  # fmt: skip


def _employment(employment_id: str, person: str, entity: str, start: str, end: str | None) -> dict[str, Any]:
    return {
        "id": employment_id,
        "type": "employment",
        "employee": {"id": person, "type": "employee"},
        "legalEntity": {"id": entity, "type": "legal-entity"},
        "status": "active",
        "start": {"date": start},
        "end": {"date": end} if end else None,
        "template": {"id": "1"},
    }


@dataclass
class FakeLucca:
    calls: list[httpx.Request] = field(default_factory=list)
    employees: dict[str, dict[str, Any]] = field(default_factory=dict)
    employments: dict[str, dict[str, Any]] = field(default_factory=dict)
    positions: dict[str, dict[str, Any]] = field(default_factory=dict)
    leaves: list[dict[str, Any]] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)
    #: The page size the fake serves at most, whatever `limit` asks (to exercise paging).
    page_cap: int = 1000

    def __post_init__(self) -> None:
        self._ids = itertools.count(1)
        for person, given, family, status, entity, department, title, manager, contracts in _PEOPLE:
            for employment_id, start, end in contracts:
                self.employments[employment_id] = _employment(employment_id, person, entity, start, end)
            current = contracts[-1][0]
            self.positions[f"3{person}"] = {
                "id": f"3{person}",
                "type": "job-position",
                "employee": {"id": person},
                "employment": {"id": current},
                "jobTitle": title,
                "department": {"id": department, "type": "department"},
                "manager": {"id": manager, "type": "employee"} if manager else None,
                "businessEstablishment": {"id": f"4{entity}"},
            }
            self.employees[person] = {
                "id": person,
                "type": "employee",
                "givenName": given,
                "familyName": family,
                "status": status,
                "email": f"{given.lower()}.{family.lower()}@boreal-conseil.example",
                "birthDay": {"day": 14, "month": 7},
                "phoneNumber": "+33 6 12 34 56 78",
                "employeeNumber": f"E{person}",
                "applicableEmployment": {"id": current, "type": "employment"},
                "applicableJobPosition": {"id": f"3{person}", "type": "job-position"},
            }
        for period, owner, account, confirmed, active, half_days, comment in _PERIODS:
            for day, is_am in half_days:
                self.leaves.append(
                    {
                        "id": str(9000 + len(self.leaves)),
                        "date": f"{day}T00:00:00",
                        "isAM": is_am,
                        "isActive": active,
                        "value": None,
                        "comment": comment,
                        "leaveAccountId": int(account),
                        "leaveAccount": {"id": int(account), "name": LEAVE_ACCOUNTS[account]},
                        "leavePeriodId": int(period),
                        "leavePeriod": {"id": int(period), "ownerId": int(owner), "isConfirmed": confirmed},
                    }
                )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.url.host == TOKEN_HOST and request.url.path == "/connect/token" and request.method == "POST":
            return self._token(request)
        if request.url.host != HOST or request.method != "GET":
            return httpx.Response(404, json={"title": "Not Found", "status": 404})
        path = request.url.path
        if path == "/api/v3/leaves":
            return self._leaves(request)
        if not path.startswith("/lucca-api/"):
            return httpx.Response(404, json={"title": "Not Found", "status": 404})
        if request.headers.get("Authorization", "").removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(401, json={"title": "Unauthorized", "status": 401})
        if request.headers.get("Api-Version") != API_VERSION:
            return httpx.Response(400, json={"title": "Api-Version header is required", "status": 400})
        params = dict(request.url.params)
        parts = path.removeprefix("/lucca-api/").split("/")
        if parts == ["legal-entities"]:
            rows = [
                e
                for e in ENTITIES
                if "isArchived" not in params or str(e["isArchived"]).lower() == params["isArchived"]
            ]
            return self._listing(rows, params, {})
        if parts == ["employees"]:
            return self._employees(params)
        if len(parts) == 2 and parts[0] == "employees":
            row = self.employees.get(parts[1])
            if row is None:
                return httpx.Response(404, json={"title": "Not Found", "status": 404})
            return httpx.Response(200, json={**row, "embedded": self._embedded([row])})
        if parts == ["employments"]:
            return self._employments(params)
        return httpx.Response(404, json={"title": "Not Found", "status": 404})

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if (form.get("client_id"), form.get("client_secret"), form.get("grant_type")) != (
            CLIENT_ID,
            CLIENT_SECRET,
            "client_credentials",
        ):
            return httpx.Response(400, json={"error": "invalid_client"})
        token = f"fake-token-{next(self._ids)}"
        self.tokens.add(token)
        return httpx.Response(200, json={"token_type": "bearer", "access_token": token, "expires_in": 1800})

    def _listing(self, rows: list[dict[str, Any]], params: dict[str, str], embedded: dict[str, Any]) -> httpx.Response:
        limit = min(int(params.get("limit", "25")), self.page_cap)
        offset = int(params.get("page", "0") or 0)
        chunk = rows[offset : offset + limit]
        following = offset + limit
        body: dict[str, Any] = {"type": "collection", "items": chunk}
        include = set(params.get("include", "").split(","))
        if "links" in include:
            body["links"] = {"prev": None, "next": {"cursor": str(following)} if following < len(rows) else None}
        if "totalCount" in include:
            body["totalCount"] = len(rows)
        if "embedded" in include:
            body["embedded"] = self._embedded(chunk) if embedded is not None else {}
        return httpx.Response(200, json=body)

    def _embedded(self, employees: list[dict[str, Any]]) -> dict[str, Any]:
        employments = {
            e["applicableEmployment"]["id"]: self.employments[e["applicableEmployment"]["id"]] for e in employees
        }
        positions = {
            e["applicableJobPosition"]["id"]: self.positions[e["applicableJobPosition"]["id"]] for e in employees
        }
        departments = {
            p["department"]["id"]: {
                "id": p["department"]["id"],
                "type": "department",
                "name": DEPARTMENTS[p["department"]["id"]],
            }
            for p in positions.values()
        }
        return {"employment": employments, "job-position": positions, "department": departments}

    def _employees(self, params: dict[str, str]) -> httpx.Response:
        rows = sorted(self.employees.values(), key=lambda e: int(e["id"]))
        if "status" in params:
            rows = [e for e in rows if e["status"] in params["status"].split(",")]
        if "id" in params:
            rows = [e for e in rows if e["id"] in params["id"].split(",")]
        if "applicableEmployment.legalEntity.id" in params:
            wanted = params["applicableEmployment.legalEntity.id"].split(",")
            rows = [e for e in rows if self.employments[e["applicableEmployment"]["id"]]["legalEntity"]["id"] in wanted]
        return self._listing(rows, params, {})

    def _employments(self, params: dict[str, str]) -> httpx.Response:
        rows = sorted(self.employments.values(), key=lambda e: int(e["id"]))

        def within(value: str | None, span: str) -> bool:
            low, high = span.split("--")
            return value is not None and (low == ".." or value >= low) and (high == ".." or value <= high)

        if "start.date.between" in params:
            rows = [e for e in rows if within(e["start"]["date"], params["start.date.between"])]
        if "end.date.between" in params:
            rows = [e for e in rows if within((e["end"] or {}).get("date"), params["end.date.between"])]
        if "employee.id" in params:
            rows = [e for e in rows if e["employee"]["id"] in params["employee.id"].split(",")]
        if "legalEntity.id" in params:
            rows = [e for e in rows if e["legalEntity"]["id"] in params["legalEntity.id"].split(",")]
        return self._listing(rows, params, {})

    def _leaves(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"lucca application={API_KEY}":
            return httpx.Response(401, json={"Status": 401, "Message": "Unauthorized"})
        params = dict(request.url.params)
        if "paging" not in params or "date" not in params or "leavePeriod.ownerId" not in params:
            return httpx.Response(400, json={"Status": 400, "Message": "paging, date and an owner bound are required"})
        operator, *bounds = params["date"].split(",")
        if operator != "between" or len(bounds) != 2:
            return httpx.Response(400, json={"Status": 400, "Message": "date"})
        low, high = date.fromisoformat(bounds[0]), date.fromisoformat(bounds[1])
        owners = params["leavePeriod.ownerId"]
        active = params.get("isActive", "true") == "true"
        rows = [
            leave
            for leave in self.leaves
            if low <= date.fromisoformat(leave["date"][:10]) <= high
            and leave["isActive"] == active
            and (owners == "notequal,0" or str(leave["leavePeriod"]["ownerId"]) in owners.split(","))
        ]
        offset, limit = (int(x) for x in params["paging"].split(","))
        return httpx.Response(200, json={"header": {}, "data": {"items": rows[offset : offset + limit]}})
