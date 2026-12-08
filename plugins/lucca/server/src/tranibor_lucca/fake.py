# SPDX-License-Identifier: Apache-2.0
"""A seeded Lucca, in memory: the HR file of Boreal Conseil, a fictional consultancy, as Lucca's public API serves it.

It runs where Lucca would (an `httpx.MockTransport`), so tests, evals and the platform's demo need no account. It
reproduces the dialect and its traps, because a fake that is kinder than the API teaches a wrong client. The shapes
were written from Lucca's public reference (developers.lucca.fr), never from a real account:

- `Authorization: lucca application=<key>`; v3 lists answer `{"data": {"items": [...]}}` and page with
  `paging=<offset>,<limit>`; the remuneration API answers `{"items", "next", "prev", "count"}` and pages with a token;
- `GET /api/v3/leaves` is a **400 without a `date` and without an owner filter**; a leave is one half day; only live
  half days are listed unless `isActive=false`; `fields` projects the answer (nested with brackets), and without it
  the whole object comes, comment included;
- `GET /api/v3/users` lists current employees unless `formerEmployees=true`; the user carries a bank detail
  (`iban`, `bic`, `rib`, `bankName`), a social-security number, a birth date and a theoretical remuneration, so a
  server that copied one would show it; a leave's `comment` carries a medical word for the same reason;
- variable items have no period filter, no state and a default `limit` of 10, sorted newest period first;
- `401` for a bad key, a plain-text `429`, and the knobs to make them happen (`key`, `fail_next`, `rate_limit_after`);
  `requests` records every call.

The date is fixed (2026-11-25): nothing here reads the clock.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx

KEY = "fake-key"
TODAY = "2026-11-25"
BASE = "https://boreal.ilucca.net"
MEDICAL_WORD = "chemotherapy"
IBAN_IN_A_LABEL = "FR76 3000 6000 0112 3456 7890 189"

_PEOPLE = [
    (1, "Camille", "Durand", "2019-03-01", None),
    (2, "Hugo", "Lemaire", "2021-09-01", None),
    (3, "Ines", "Rocher", "2022-01-10", None),
    (4, "Malik", "Benali", "2023-05-02", "2026-10-31"),
    (5, "Sofia", "Marchetti", "2026-11-03", None),
    (6, "Theo", "Gauthier", "2020-02-17", None),
]


def _user(ident: int, first: str, last: str, start: str, end: str | None) -> dict[str, Any]:
    return {
        "id": ident,
        "firstName": first,
        "lastName": last,
        "name": f"{first} {last}",
        "displayName": f"{last} {first}",
        "login": f"{first}.{last}".lower(),
        "mail": f"{first}.{last}@boreal.example".lower(),
        "dtContractStart": f"{start}T00:00:00",
        "dtContractEnd": f"{end}T00:00:00" if end else None,
        "departmentId": 10,
        "department": {"id": 10, "name": "Consulting"},
        "legalEntityId": 1,
        "employeeNumber": f"E{ident:04d}",
        "jobTitle": "Consultant",
        "gender": "Undefined",
        "birthDate": "1988-04-12T00:00:00",
        "insuranceNumber": "188041234567890",
        "personalEmail": f"{first}.{last}@mail.example".lower(),
        "bankName": "Banque Fictive",
        "rib": "30006 00001 12345678901 89",
        "iban": "FR7630006000011234567890189",
        "bic": "AGRIFRPP",
        "applicationData": {"theoreticalRemuneration": 4200, "fullTimeEquivalent": 1},
    }


def _halves(
    days: list[str], *, active: bool = True, value: str | None = None
) -> list[tuple[str, bool, bool, str | None]]:
    """`days` is `YYYY-MM-DD` (both halves), `YYYY-MM-DDa` (morning only) or `YYYY-MM-DDp` (afternoon only)."""
    out = []
    for day in days:
        if day.endswith("a"):
            out.append((day[:10], True, active, value))
        elif day.endswith("p"):
            out.append((day[:10], False, active, value))
        else:
            out += [(day, True, active, value), (day, False, active, value)]
    return out


def _weekdays(first: str, last: str) -> list[str]:
    from datetime import date, timedelta

    start, end = date.fromisoformat(first), date.fromisoformat(last)
    return [
        (start + timedelta(n)).isoformat()
        for n in range((end - start).days + 1)
        if (start + timedelta(n)).weekday() < 5
    ]


#: (period id, owner, [(date, isAM, isActive, value)] with its account, isConfirmed, [log statuses], comment)
def _periods() -> list[dict[str, Any]]:
    medical = f"{MEDICAL_WORD}, sick note"
    spec: list[tuple[int, int, int, list[tuple[str, bool, bool, str | None]], bool, list[int], str]] = [
        (101, 1, 1, _halves(_weekdays("2026-11-09", "2026-11-13")), True, [0, 2], "holiday"),
        (102, 2, 2, _halves(["2026-11-20"]), True, [0, 2], ""),
        (103, 3, 3, _halves(_weekdays("2026-11-16", "2026-11-17")), True, [0, 2], medical),
        (104, 6, 1, _halves(["2026-11-26a"]), False, [0], ""),
        (105, 1, 1, _halves(_weekdays("2026-10-29", "2026-11-03")), True, [0, 2], ""),
        (106, 2, 1, _halves(_weekdays("2026-11-23", "2026-11-24")), False, [0, 3], f"refused, see {IBAN_IN_A_LABEL}"),
        (107, 6, 1, _halves(["2026-11-02"], active=False), False, [0, 2, 4], ""),
        (108, 4, 1, _halves(_weekdays("2026-10-26", "2026-10-30")), True, [0, 2], ""),
        (110, 6, 2, _halves(["2026-12-01"], value="PT2H"), True, [0, 2], ""),
    ]
    out = [
        {
            "id": pid,
            "owner": owner,
            "account": account,
            "halves": halves,
            "confirmed": confirmed,
            "logs": logs,
            "comment": comment,
        }
        for pid, owner, account, halves, confirmed, logs, comment in spec
    ]
    # One period over two accounts: Monday a paid day, Tuesday an RTT day.
    out.append(
        {
            "id": 109,
            "owner": 1,
            "account": 1,
            "halves": _halves(["2026-12-21"]),
            "confirmed": True,
            "logs": [0, 2],
            "comment": "",
        }
    )
    out.append(
        {
            "id": 109,
            "owner": 1,
            "account": 2,
            "halves": _halves(["2026-12-22"]),
            "confirmed": True,
            "logs": [0, 2],
            "comment": "",
        }
    )
    return out


def _leaves() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in _periods():
        logs = [
            {"id": 1000 + n, "date": f"2026-10-{20 + n:02d}T09:00:00", "comment": "", "status": s}
            for n, s in enumerate(p["logs"])
        ]
        period = {"id": p["id"], "ownerId": p["owner"], "isConfirmed": p["confirmed"], "logs": logs}
        for day, is_am, active, value in p["halves"]:
            rows.append(
                {
                    "id": f"{p['id']}-{p['account']}-{day}-{'am' if is_am else 'pm'}",
                    "date": day,
                    "isAM": is_am,
                    "isActive": active,
                    "value": value,
                    "comment": p["comment"],
                    "leaveAccountId": p["account"],
                    "leaveAccount": {"id": p["account"], "name": f"Account {p['account']}"},
                    "leavePeriodId": p["id"],
                    "leavePeriod": period,
                }
            )
    return rows


def _nature(ident: int, name: str, kind: str, category: str | None) -> dict[str, Any]:
    return {
        "id": ident,
        "name": name,
        "type": kind,
        "category": {"id": 7, "code": category} if category else None,
        "establishments": [{"id": 1, "name": "Boreal Conseil", "currencyCode": "EUR", "currencySymbol": "EUR"}],
    }


NATURES = {
    1: _nature(1, "Exceptional bonus", "Amount", "BONUS"),
    2: _nature(2, "Bonus advance", "Amount", None),
    3: _nature(3, "Meal allowance (days)", "Number", None),
    4: _nature(4, f"Remote work flat fee {IBAN_IN_A_LABEL}", "Amount", None),
    5: _nature(5, "Overtime (hours)", "Number", None),
}


def _item(ident: int, owner: int, nature: int, amount: float, period: str, *, deleted: bool = False) -> dict[str, Any]:
    first, last = next((f, name) for i, f, name, _, _ in _PEOPLE if i == owner)
    return {
        "id": ident,
        "amount": amount,
        "natureId": nature,
        "workContractId": 500 + owner,
        "amendmentId": 0,
        "comments": "",
        "period": f"{period}-01",
        "nature": NATURES[nature],
        "workContract": {
            "workContractId": 500 + owner,
            "amendmentId": 0,
            "ownerId": owner,
            "owner": {
                "id": owner,
                "firstName": first,
                "lastName": last,
                "name": f"{first} {last}",
                "displayName": f"{last} {first}",
            },
            "startsOn": "2019-03-01",
            "endsOn": None,
        },
        "isDeleted": deleted,
    }


def _items() -> list[dict[str, Any]]:
    return [
        _item(1, 1, 1, 1200.0, "2026-11"),
        _item(2, 2, 2, 2000.0, "2026-11"),
        _item(3, 6, 3, 18, "2026-11"),
        _item(4, 3, 4, 40.0, "2026-11"),
        _item(5, 5, 5, 6.5, "2026-11"),
        _item(6, 1, 1, 999.0, "2026-11", deleted=True),
        _item(7, 1, 4, 40.0, "2026-10"),
        _item(8, 6, 3, 20, "2026-10"),
        _item(9, 2, 1, 500.0, "2026-12"),
    ]


def _project(value: Any, tree: dict[str, Any] | None) -> Any:
    """Lucca's `fields`: keep the named keys, nested ones with brackets."""
    if tree is None:
        return value
    if isinstance(value, list):
        return [_project(v, tree) for v in value]
    if isinstance(value, dict):
        return {k: _project(v, tree[k] or None) for k, v in value.items() if k in tree}
    return value


def _parse_fields(text: str) -> dict[str, Any]:
    tree: dict[str, Any] = {}
    depth, start = 0, 0
    parts = []
    for i, ch in enumerate(text + ","):
        depth += ch == "["
        depth -= ch == "]"
        if ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    for part in parts:
        if not part or part.startswith("collection."):
            continue
        name, _, rest = part.partition("[")
        tree[name] = _parse_fields(rest[:-1]) if rest else None
    return tree


def _compare(value: str | None, spec: str) -> bool:
    """Lucca's `({comparator},)?{date}` filter on a date or date-time (compared on its day)."""
    day = value[:10] if value else None
    if spec == "null":
        return day is None
    comparator, _, rest = spec.partition(",")
    if comparator == "notequal":
        return day is not None if rest == "null" else day != rest
    if day is None:
        return False
    if comparator == "since":
        return day >= rest
    if comparator == "until":
        return day <= rest
    if comparator == "between":
        low, _, high = rest.partition(",")
        return low <= day <= high
    return day == spec


class FakeLucca:
    def __init__(self) -> None:
        self.key = KEY
        self.requests: list[httpx.Request] = []
        self.fail_next: list[int] = []
        self.rate_limit_after: int | None = None
        self.retry_in = 1
        self.data: dict[str, list[dict[str, Any]]] = {
            "users": [_user(*p) for p in _PEOPLE],
            "leaves": _leaves(),
            "items": _items(),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_next:
            return httpx.Response(self.fail_next.pop(0), text="upstream failure")
        if self.rate_limit_after is not None and len(self.requests) > self.rate_limit_after:
            return httpx.Response(429, text=f"Too many requests, retry in {self.retry_in} seconds")
        if request.headers.get("authorization") != f"lucca application={self.key}":
            return httpx.Response(401, json={"message": "Unauthorized"})
        params = dict(request.url.params)
        path = request.url.path
        if path == "/api/v3/users":
            return self._users(params)
        if path == "/api/v3/leaves":
            return self._leaves(params)
        if path == "/remuneration/api/variable-items":
            return self._variable_items(params)
        return httpx.Response(404, json={"message": "not found"})

    # ── v3 ──

    @staticmethod
    def _paging(params: dict[str, str], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        offset, _, limit = params.get("paging", "0,1000").partition(",")
        return rows[int(offset) : int(offset) + int(limit)]

    @staticmethod
    def _answer(params: dict[str, str], rows: list[dict[str, Any]]) -> httpx.Response:
        tree = _parse_fields(params["fields"]) if params.get("fields") else None
        return httpx.Response(200, json={"data": {"items": _project(rows, tree)}})

    def _users(self, params: dict[str, str]) -> httpx.Response:
        rows = list(self.data["users"])
        if params.get("formerEmployees") != "true":
            rows = [u for u in rows if u["dtContractEnd"] is None or u["dtContractEnd"][:10] >= TODAY]
        if "id" in params:
            wanted = {int(i) for i in params["id"].split(",")}
            rows = [u for u in rows if u["id"] in wanted]
        for field in ("dtContractStart", "dtContractEnd"):
            if field in params:
                rows = [u for u in rows if _compare(u[field], params[field])]
        return self._answer(params, self._paging(params, rows))

    def _leaves(self, params: dict[str, str]) -> httpx.Response:
        if "date" not in params or not any(k.startswith("leavePeriod.owner") for k in params):
            return httpx.Response(400, json={"message": "date and an owner filter are required"})
        rows = [leave for leave in self.data["leaves"] if _compare(leave["date"], params["date"])]
        owners = params.get("leavePeriod.ownerId")
        if owners and owners != "notequal,0":
            wanted = {int(i) for i in owners.split(",")}
            rows = [leave for leave in rows if leave["leavePeriod"]["ownerId"] in wanted]
        live = params.get("isActive") != "false"
        rows = [leave for leave in rows if leave["isActive"] is live]
        return self._answer(params, self._paging(params, rows))

    # ── remuneration ──

    def _variable_items(self, params: dict[str, str]) -> httpx.Response:
        limit = int(params.get("limit", "10"))
        if not 1 <= limit <= 100:
            return httpx.Response(400, json={"title": "limit is between 1 and 100", "status": 400})
        rows = sorted(self.data["items"], key=lambda i: (i["period"], -i["id"]), reverse=True)
        if params.get("IncludeDeleted") != "true":
            rows = [i for i in rows if not i["isDeleted"]]
        if "OwnerIds" in params:
            wanted = {int(i) for i in params["OwnerIds"].split(",")}
            rows = [i for i in rows if i["workContract"]["ownerId"] in wanted]
        token = params.get("page")
        offset = int(json.loads(base64.urlsafe_b64decode(token))["o"]) if token else 0
        end = offset + limit
        nxt = base64.urlsafe_b64encode(json.dumps({"o": end}).encode()).decode() if end < len(rows) else None
        return httpx.Response(200, json={"items": rows[offset:end], "next": nxt, "prev": None, "count": len(rows)})
