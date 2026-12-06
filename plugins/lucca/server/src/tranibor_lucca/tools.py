# SPDX-License-Identifier: Apache-2.0
"""The six tools of `hr-admin/hr-admin@1` over Lucca. All reads.

Mapping (the procedure's table says the same; pages read on 2026-12-06):

- `get_provider`: the legal entities (`GET /lucca-api/legal-entities`), their ISO alpha-3 country turned alpha-2;
- employees: `GET /lucca-api/employees` with `include=embedded`, which brings each one's applicable employment
  (the contract: legal entity, start and end dates) and job position (job title, department, manager). Only
  those fields are read: never `birthDay`, `phoneNumber`, `employeeNumber`, `portrait` nor the personal record.
  Lucca's `search` is a name prefix, so the profile's substring and the department's name are filtered here;
- movements: employments that start (arrivals) or end (departures) between the two days
  (`GET /lucca-api/employments`), a change of contract with no gap (one ends, the next starts the day after) being
  neither;
- leaves: the legacy Absences API's half-days (`GET /api/v3/leaves`, one record per half-day) of the month, grouped
  per leave period and leave account into one leave: its first and last day in the month, whether it starts in the
  afternoon or ends at noon, and its days (half a day per half-day record). The kind comes from the leave account's
  name (built-in rules, then `LUCCA_LEAVE_KINDS`), which is never returned; the state from the period's
  confirmation (`requested`, `approved`) or the record's deletion (`cancelled`: Lucca does not tell a cancelled
  leave from a refused one, so `refused` is never answered);
- leave balances: `not_supported`. No read of balances is documented in either API.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .client import LuccaClient
from .config import Settings
from .errors import NotFound, NotSupported, Refused
from .rules import page

PROVIDER = "lucca"
STATUSES = {"active": "active", "upcoming": "upcoming", "deactivated": "departed"}
LEAVE_KINDS = ("paid_leave", "reduced_hours", "sick_leave", "unpaid_leave", "parental_leave", "other")
LEAVE_STATES = ("requested", "approved", "refused", "cancelled")
MAX_SPAN_DAYS = 366
_ID = re.compile(r"^[0-9A-Za-z_-]{1,40}$")
_PERIOD = re.compile(r"^([0-9]{4})-(0[1-9]|1[0-2])$")
#: ISO 3166-1 alpha-3 → alpha-2, for the countries a legal entity is likely to be in; any other is `null`.
ALPHA2 = {
    "FRA": "FR", "BEL": "BE", "LUX": "LU", "CHE": "CH", "DEU": "DE", "NLD": "NL", "ESP": "ES", "ITA": "IT",
    "PRT": "PT", "GBR": "GB", "IRL": "IE", "AUT": "AT", "POL": "PL", "MAR": "MA", "TUN": "TN", "SEN": "SN",
    "CAN": "CA", "USA": "US", "MCO": "MC",
}  # fmt: skip
#: A leave account's name → the profile's kind, first match wins (accents and case ignored). Medical words go first,
#: so that "congé maladie" is a sick leave and never a paid one.
_KIND_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), kind)
    for pattern, kind in (
        (r"maladie|\bsick|arret de travail|accident du travail|ziekte|krank|hospitali", "sick_leave"),
        (r"parental|paternit|maternit|naissance|adoption|ouderschap|zwangerschap|vaderschap|moederschap",
         "parental_leave"),
        (r"sans solde|unpaid|non pay|non remuner|onbetaald|unbezahlt", "unpaid_leave"),
        (r"\brtt\b|\bjrtt\b|reduction du temps|\badv\b|arbeidsduurvermindering", "reduced_hours"),
        (r"conges? payes?|\bcp\b|paid leave|annual leave|conges? annuels?|vacances|vakantie", "paid_leave"),
    )
)  # fmt: skip


def _id(value: str, name: str) -> str:
    text = str(value).strip()
    if not _ID.match(text):
        raise Refused(f"`{name}` is a Lucca id")
    return text


def _day(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise Refused(f"`{name}` is a date, YYYY-MM-DD") from error


def _ref(row: dict[str, Any], name: str) -> str | None:
    ref = row.get(name)
    return str(ref["id"]) if isinstance(ref, dict) and ref.get("id") is not None else None


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in folded if not unicodedata.combining(c))


def _days(half_days: int) -> str:
    whole, half = divmod(half_days, 2)
    return f"{whole}.5" if half else f"{whole}.0"


class LuccaTools:
    def __init__(self, client: LuccaClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    # ── helpers ──────────────────────────────────────────────────────────────

    def _entities(self, entity_id: str | None) -> list[str] | None:
        """The legal entities a call is bounded to: the one asked (served), the configured ones, or all (None)."""
        if entity_id is not None:
            wanted = _id(entity_id, "entity_id")
            if self.settings.entities and wanted not in self.settings.entities:
                raise Refused(f"the legal entity {wanted} is not one this instance serves")
            return [wanted]
        return list(self.settings.entities) or None

    def kind_of(self, account_name: str) -> str:
        configured = self.settings.leave_kinds.get(account_name.strip().casefold())
        if configured:
            return configured
        plain = _plain(account_name)
        return next((kind for pattern, kind in _KIND_RULES if pattern.search(plain)), "other")

    def _employee(self, row: dict[str, Any], related: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
        employment = related.get("employment", {}).get(_ref(row, "applicableEmployment") or "", {})
        position = related.get("job-position", {}).get(_ref(row, "applicableJobPosition") or "", {})
        department = related.get("department", {}).get(_ref(position, "department") or "", {})
        name = " ".join(str(row.get(part) or "").strip() for part in ("givenName", "familyName")).strip()
        email = row.get("email")
        return {
            "id": str(row["id"]),
            "display_name": name or str(row["id"]),
            "email": str(email) if email else None,
            "entity_id": _ref(employment, "legalEntity"),
            "department": str(department["name"]) if department.get("name") else None,
            "job_title": str(position["jobTitle"]) if position.get("jobTitle") else None,
            "manager_employee_id": _ref(position, "manager"),
            "start_date": ((employment.get("start") or {}).get("date")) or None,
            "end_date": ((employment.get("end") or {}).get("date")) or None,
            "status": STATUSES.get(str(row.get("status")), "active"),
        }

    async def _employees(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        rows, related = await self.client.all("/lucca-api/employees", params, embedded=True)
        return [self._employee(row, related) for row in rows]

    # ── tools ────────────────────────────────────────────────────────────────

    async def get_provider(self) -> dict[str, Any]:
        rows, _ = await self.client.all("/lucca-api/legal-entities", {"isArchived": "false"})
        served = set(self.settings.entities)
        entities: list[dict[str, str | None]] = [
            {
                "id": str(row["id"]),
                "name": str(row.get("legalName") or row["id"]),
                "country": ALPHA2.get(str(row.get("countryCode") or "").upper()),
            }
            for row in rows
            if not served or str(row["id"]) in served
        ]
        entities.sort(key=lambda e: (str(e["name"]).casefold(), str(e["id"])))
        return {"instance": self.settings.instance, "provider": PROVIDER, "entities": entities}

    async def list_employees(
        self,
        name: str | None,
        entity_id: str | None,
        department: str | None,
        include_departed: bool,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"status": "active,upcoming,deactivated" if include_departed else "active,upcoming"}
        entities = self._entities(entity_id)
        if entities:
            params["applicableEmployment.legalEntity.id"] = ",".join(entities)
        rows = [
            e
            for e in await self._employees(params)
            if (name is None or name.casefold() in e["display_name"].casefold())
            and (department is None or (e["department"] or "").casefold() == department.strip().casefold())
            and (include_departed or e["status"] != "departed")
        ]
        rows.sort(key=lambda e: (e["display_name"].casefold(), e["id"]))
        query = {"tool": "list_employees", "name": name, "entity_id": entity_id, "department": department}
        chunk, following = page(rows, limit, cursor, {**query, "include_departed": include_departed})
        return {"employees": chunk, "total": len(rows), "next_cursor": following}

    async def get_employee(self, employee_id: str) -> dict[str, Any]:
        wanted = _id(employee_id, "employee_id")
        body = await self.client.get(f"/lucca-api/employees/{wanted}", {"include": "embedded"})
        related = body.get("embedded") if isinstance(body.get("embedded"), dict) else {}
        employee = self._employee(body, related or {})
        if self.settings.entities and employee["entity_id"] not in self.settings.entities:
            raise NotFound(f"no employee {wanted} in the legal entities this instance serves")
        return {"employee": employee}

    async def list_leaves(
        self,
        period: str,
        employee_id: str | None,
        entity_id: str | None,
        kind: str | None,
        state: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        matched = _PERIOD.match(period or "")
        if not matched:
            raise Refused("`period` is a calendar month, YYYY-MM")
        if kind is not None and kind not in LEAVE_KINDS:
            raise Refused(f"`kind` is one of {', '.join(LEAVE_KINDS)}")
        if state is not None and state not in LEAVE_STATES:
            raise Refused(f"`state` is one of {', '.join(LEAVE_STATES)}")
        first = date(int(matched.group(1)), int(matched.group(2)), 1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        query = {"tool": "list_leaves", "period": period, "employee_id": employee_id, "entity_id": entity_id}
        query |= {"kind": kind, "state": state}
        if state == "refused":
            # Lucca keeps a refused leave as a deleted one, like a cancelled one: none is ever answered `refused`.
            page([], limit, cursor, query)
            return {"leaves": [], "total": 0, "next_cursor": None}
        params: dict[str, Any] = {
            "date": f"between,{first.isoformat()},{last.isoformat()}",
            "fields": "id,date,isAM,isActive,leaveAccount[id,name],leavePeriod[id,ownerId,isConfirmed]",
        }
        if state == "cancelled":
            params["isActive"] = "false"
        owners = await self._owners(employee_id, entity_id)
        if owners is not None and not owners:
            page([], limit, cursor, query)
            return {"leaves": [], "total": 0, "next_cursor": None}
        params["leavePeriod.ownerId"] = ",".join(owners) if owners else "notequal,0"
        leaves = [
            leave
            for leave in self._grouped(await self.client.leaves(params))
            if (kind is None or leave["kind"] == kind) and (state is None or leave["state"] == state)
        ]
        leaves.sort(key=lambda leave: (leave["start_date"], leave["employee_id"], leave["id"]))
        chunk, following = page(leaves, limit, cursor, query)
        return {"leaves": chunk, "total": len(leaves), "next_cursor": following}

    async def _owners(self, employee_id: str | None, entity_id: str | None) -> list[str] | None:
        """Whose leaves are read: the employee asked, the employees of the entities the call is bounded to, or
        anyone (None). The legacy API counts owners by the same user id as the Lucca API's employee id."""
        entities = self._entities(entity_id)
        if employee_id is not None:
            wanted = _id(employee_id, "employee_id")
            if not wanted.isdigit():
                raise Refused("`employee_id` is a Lucca employee id (digits)")
            if entities:
                in_scope = await self._employees(
                    {
                        "id": wanted,
                        "status": "active,upcoming,deactivated",
                        "applicableEmployment.legalEntity.id": ",".join(entities),
                    }
                )
                return [e["id"] for e in in_scope]
            return [wanted]
        if not entities:
            return None
        employees = await self._employees(
            {"status": "active,upcoming,deactivated", "applicableEmployment.legalEntity.id": ",".join(entities)}
        )
        return sorted({e["id"] for e in employees if e["id"].isdigit()}, key=int)

    def _grouped(self, half_days: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One leave per leave period and leave account, from its half-day records."""
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for record in half_days:
            period = record.get("leavePeriod") or {}
            account = record.get("leaveAccount") or {}
            if not isinstance(period, dict) or period.get("id") is None or not record.get("date"):
                continue
            account_id = str(account.get("id") if isinstance(account, dict) else record.get("leaveAccountId"))
            groups[(str(period["id"]), account_id)].append(record)
        leaves = []
        for (period_id, account_id), records in groups.items():
            records.sort(key=lambda r: (str(r["date"])[:10], not bool(r.get("isAM"))))
            first, last = records[0], records[-1]
            period = first.get("leavePeriod") or {}
            account = first.get("leaveAccount") or {}
            name = str(account.get("name") or "") if isinstance(account, dict) else ""
            if not all(r.get("isActive", True) for r in records):
                state = "cancelled"
            else:
                state = "approved" if period.get("isConfirmed") else "requested"
            leaves.append(
                {
                    "id": f"{period_id}.{account_id}",
                    "employee_id": str(period.get("ownerId")),
                    "kind": self.kind_of(name),
                    "start_date": str(first["date"])[:10],
                    "starts_afternoon": not bool(first.get("isAM")),
                    "end_date": str(last["date"])[:10],
                    "ends_morning": bool(last.get("isAM")),
                    "days": _days(len({(str(r["date"])[:10], bool(r.get("isAM"))) for r in records})),
                    "state": state,
                }
            )
        return leaves

    async def list_leave_balances(
        self, as_of: str, employee_id: str | None, entity_id: str | None, limit: int | None, cursor: str | None
    ) -> dict[str, Any]:
        _day(as_of, "as_of")
        if employee_id is not None:
            _id(employee_id, "employee_id")
        self._entities(entity_id)
        page([], limit, cursor, {"tool": "list_leave_balances", "as_of": as_of})
        raise NotSupported(
            "Lucca's public APIs serve no read of leave balances (developers.luccasoftware.com, read on "
            "2026-12-06): a person reads them in Lucca, or from the payroll provider"
        )

    async def list_movements(
        self,
        from_: str,
        to: str,
        entity_id: str | None,
        kind: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        start, end = _day(from_, "from"), _day(to, "to")
        if end < start:
            raise Refused("`to` is on or after `from`")
        if (end - start).days > MAX_SPAN_DAYS:
            raise Refused(f"at most {MAX_SPAN_DAYS} days between `from` and `to`")
        if kind not in (None, "arrival", "departure"):
            raise Refused("`kind` is arrival or departure")
        entities = self._entities(entity_id)
        span = f"{start.isoformat()}--{end.isoformat()}"
        bound = {"legalEntity.id": ",".join(entities)} if entities else {}
        found: list[tuple[str, dict[str, Any]]] = []
        if kind in (None, "arrival"):
            rows, _ = await self.client.all("/lucca-api/employments", {**bound, "start.date.between": span})
            found += [("arrival", row) for row in rows]
        if kind in (None, "departure"):
            rows, _ = await self.client.all("/lucca-api/employments", {**bound, "end.date.between": span})
            found += [("departure", row) for row in rows]
        owners = sorted({_ref(row, "employee") or "" for _, row in found} - {""})
        movements: list[dict[str, Any]] = []
        if owners:
            contracts, _ = await self.client.all("/lucca-api/employments", {"employee.id": ",".join(owners)})
            employees = {
                e["id"]: e
                for e in await self._employees({"id": ",".join(owners), "status": "active,upcoming,deactivated"})
            }
            for what, row in found:
                if _continued(what, row, contracts):
                    continue
                who = _ref(row, "employee") or ""
                employee = employees.get(who, {})
                when = ((row.get("start") if what == "arrival" else row.get("end")) or {}).get("date")
                movements.append(
                    {
                        "employee_id": who,
                        "display_name": employee.get("display_name"),
                        "kind": what,
                        "date": str(when),
                        "entity_id": _ref(row, "legalEntity"),
                        "department": employee.get("department"),
                        "job_title": employee.get("job_title"),
                        "manager_employee_id": employee.get("manager_employee_id"),
                    }
                )
        movements.sort(key=lambda m: (m["date"], m["kind"], m["employee_id"]))
        query = {"tool": "list_movements", "from": from_, "to": to, "entity_id": entity_id, "kind": kind}
        chunk, following = page(movements, limit, cursor, query)
        return {"movements": chunk, "total": len(movements), "next_cursor": following}


def _continued(what: str, row: dict[str, Any], contracts: list[dict[str, Any]]) -> bool:
    """A change of contract, not a movement: another employment of the same person ends the day before this one
    starts (an arrival), or starts the day after this one ends (a departure), or overlaps it."""
    who = _ref(row, "employee")
    day = ((row.get("start") if what == "arrival" else row.get("end")) or {}).get("date")
    if who is None or not day:
        return False
    pivot = date.fromisoformat(str(day))
    for other in contracts:
        if str(other.get("id")) == str(row.get("id")) or _ref(other, "employee") != who:
            continue
        other_start = date.fromisoformat(str((other.get("start") or {}).get("date") or "9999-12-31"))
        other_end_raw = (other.get("end") or {}).get("date")
        other_end = date.fromisoformat(str(other_end_raw)) if other_end_raw else date.max
        if what == "arrival" and other_start < pivot and other_end >= pivot - timedelta(days=1):
            return True
        if what == "departure" and other_end > pivot and other_start <= pivot + timedelta(days=1):
            return True
    return False
