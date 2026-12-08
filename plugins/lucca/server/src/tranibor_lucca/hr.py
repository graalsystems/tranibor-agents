# SPDX-License-Identifier: Apache-2.0
"""The five tools of `hr-admin/hr-admin@1`, mapped onto Lucca's public API.

Where Lucca's dialect and the profile's differ, this file says so and never approximates:

- **Absences** come from Lucca's *leaves* (`GET /api/v3/leaves`): one row per half day, each in a leave account (Lucca's
  name for a type of leave) and in a leave period (the continuous absence, approved or not). The server regroups the
  half days of a period and an account into one absence. Lucca lists leaves for a date range, so `from` or `to` is
  needed (`not_supported` otherwise), and an absence's dates and days are those of its half days **inside** the range.
- **Leave balances** are `not_supported`: the pages of Lucca's public API this server was written from have no read
  of a leave counter.
- **Movements** come from the users' contract dates (`GET /api/v3/users`): `dtContractStart` is an arrival,
  `dtContractEnd` a departure. Lucca's user has no contract type and no departure reason: those two optional fields
  are not served.
- **Pay variables** come from Lucca's remuneration API (`GET /remuneration/api/variable-items`). It has no period
  filter and no state, so the server reads newest period first and stops past the period asked for, and a `state`
  filter is `not_supported`; every variable is answered `draft`, the profile's most cautious state (Lucca does not say
  whether one was handed to the payroll provider).

Lucca's `leaveAccount` and variable `nature` are an administrator's own names: they map to the profile's kinds
through two settings (`LUCCA_LEAVE_KINDS`, `LUCCA_PAY_KINDS`), and what is not mapped is `other`.
No leave comment, certificate, salary or bank detail is requested.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import Lucca
from .errors import Failure, refused
from .guard import refuse_bank_details, scrub

SNAPSHOT_TTL = 30.0
USERS_TTL = 300.0
DEFAULT_LIMIT = 100
HALF_DAY = Decimal("0.5")

ABSENCE_KINDS = ("paid_leave", "unpaid_leave", "sick", "time_off_in_lieu", "parental", "other")
ABSENCE_STATES = ("requested", "approved", "rejected", "cancelled")
BALANCE_KINDS = ("paid_leave", "time_off_in_lieu", "other")
MOVEMENT_KINDS = ("arrival", "departure")
PAY_KINDS = ("absence", "bonus", "allowance", "flat_fee", "bonus_advance", "overtime", "other")
PAY_STATES = ("draft", "validated", "exported")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
MAX_TEXT = 200

#: Lucca's `LeavePeriodLog.status` to the profile's state. 5 (cancellation pending) is still an approved absence.
LOG_STATE = {0: "requested", 2: "approved", 3: "rejected", 4: "cancelled", 5: "approved"}

Row = dict[str, Any]
Loader = Callable[[], Awaitable[list[Row]]]


def _unexpected(what: str) -> Failure:
    return Failure("backend_error", f"Lucca answered something its documentation does not describe: {what}")


# ───────────────────────────── arguments ─────────────────────────────


def _text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise refused(f"`{name}` is a non-empty text of at most {MAX_TEXT} characters")
    return value.strip()


def _person_id(value: Any) -> str:
    text = _text("person_id", value)
    if not text.isdigit():
        raise refused("`person_id` is the number Lucca gives a user: take it from a list")
    return text


def _date(name: str, value: Any) -> str:
    if not isinstance(value, str) or not DATE.match(value):
        raise refused(f"`{name}` is a date written YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise refused(f"`{name}` is not a real date") from None
    return value


def _enum(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise refused(f"`{name}` is one of {', '.join(allowed)}")
    return str(value)


def _limit(value: Any) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise refused("`limit` is a whole number from 1 to 100")
    return value


def _only(args: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    """The arguments that carry a value, once they are known and free of bank details."""
    refuse_bank_details(args)
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise refused(f"unknown argument(s): {', '.join(unknown)}")
    return {k: v for k, v in args.items() if v is not None}


def _checked(given: dict[str, Any], dates: tuple[str, ...], enums: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    """The common checks: person, e-mail, dates (and their order), enums, limit."""
    out = dict(given)
    if "person_id" in out:
        out["person_id"] = _person_id(out["person_id"])
    if "email" in out:
        out["email"] = _text("email", out["email"]).lower()
    for name in dates:
        if name in out:
            out[name] = _date(name, out[name])
    if "from" in out and "to" in out and out["from"] > out["to"]:
        raise refused("`from` is after `to`")
    for name, allowed in enums.items():
        if name in out:
            out[name] = _enum(name, out[name], allowed)
    if "limit" in out:
        out["limit"] = _limit(out["limit"])
    return out


def _key(tool: str, args: dict[str, Any]) -> str:
    body = {k: v for k, v in args.items() if k not in ("limit", "cursor")}
    return hashlib.sha256(json.dumps([tool, body], sort_keys=True).encode()).hexdigest()[:12]


def _encode(offset: int, key: str) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset, "k": key}).encode()).decode().rstrip("=")


def _decode(cursor: str, key: str) -> int:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        body = json.loads(base64.urlsafe_b64decode(padded))
        offset, said = body["o"], body["k"]
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise refused("bad_cursor: hand back the previous page's `next_cursor` as it came") from None
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0 or said != key:
        raise refused("bad_cursor: this cursor belongs to another question; hand back the one this question gave")
    return offset


def _decimal(value: Any, what: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise _unexpected(f"`{what}` is not a number") from None


def _text_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _day(value: Any, what: str) -> str:
    """The `YYYY-MM-DD` of a Lucca date or date-time."""
    if not isinstance(value, str) or not DATE.match(value[:10]):
        raise _unexpected(f"`{what}` is not a date")
    return value[:10]


# ───────────────────────────── the service ─────────────────────────────


class HrAdmin:
    def __init__(
        self,
        lucca: Lucca,
        *,
        instance: str,
        tenant: str,
        leave_kinds: dict[str, str],
        pay_kinds: dict[str, str],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lucca = lucca
        self.instance = instance
        self.tenant = tenant
        self.leave_kinds = leave_kinds
        self.pay_kinds = pay_kinds
        self._clock = clock
        self._snapshots: dict[str, tuple[float, list[Row]]] = {}

    # ── reading with a snapshot ──

    async def _held(self, key: str, ttl: float, load: Loader) -> list[Row]:
        now = self._clock()
        held = self._snapshots.get(key)
        if held is not None and held[0] > now:
            return held[1]
        rows = await load()
        self._snapshots = {k: v for k, v in self._snapshots.items() if v[0] > now}
        self._snapshots[key] = (now + ttl, rows)
        return rows

    async def _people(self) -> dict[str, Row]:
        """Every user, former ones too, by id: `{id, name, email?}`. Only these three fields are asked for."""

        async def load() -> list[Row]:
            return await self.lucca.scan_v3("/api/v3/users", {"fields": "id,name,mail", "formerEmployees": "true"})

        rows = await self._held("users", USERS_TTL, load)
        return {str(r["id"]): r for r in rows if r.get("id") is not None}

    @staticmethod
    def _person(ident: str, people: dict[str, Row], fallback: str | None = None) -> Row:
        row = people.get(ident, {})
        name = row.get("name") or fallback or "(unknown)"
        out: Row = {"id": ident, "name": str(name)}
        if isinstance(row.get("mail"), str) and row["mail"]:
            out["email"] = row["mail"]
        return out

    async def _owner(self, args: dict[str, Any]) -> str | bool | None:
        """The user id the question is about: an id, `None` for everyone, `False` when the e-mail matches nobody."""
        if "person_id" in args:
            return str(args["person_id"])
        if "email" in args:
            people = await self._people()
            found = [i for i, r in people.items() if str(r.get("mail", "")).lower() == args["email"]]
            return found[0] if found else False
        return None

    def _page(self, tool: str, args: dict[str, Any], rows: list[Row]) -> tuple[list[Row], int, str | None]:
        key = _key(tool, args)
        limit = args.get("limit", DEFAULT_LIMIT)
        offset = _decode(args["cursor"], key) if args.get("cursor") else 0
        if offset > len(rows):
            raise refused("bad_cursor: the answer is shorter than this cursor's position; ask again from the start")
        end = offset + limit
        return rows[offset:end], len(rows), _encode(end, key) if end < len(rows) else None

    # ── get_provider ──

    async def get_provider(self, **args: Any) -> Row:
        _only(args, set())
        # One cheap read, so that a wrong or revoked key is said here, not on the first real question.
        await self.lucca.get("/api/v3/users", {"fields": "id", "paging": "0,1"})
        return {"instance": self.instance, "provider": "Lucca", "entity": self.tenant}

    # ── absences ──

    def _absence_kind(self, account_id: Any) -> str:
        return self.leave_kinds.get(str(account_id), "other")

    @staticmethod
    def _absence_state(period: Row, active: bool) -> str:
        logs = [log for log in period.get("logs") or [] if isinstance(log, dict) and "status" in log]
        if logs:
            status = max(logs, key=lambda log: str(log.get("date", "")))["status"]
            if status not in LOG_STATE:
                raise _unexpected(f"a leave period status `{status}`")
            return LOG_STATE[status]
        if not active:
            return "cancelled"
        return "approved" if period.get("isConfirmed") else "requested"

    async def list_absences(self, **args: Any) -> Row:
        given = _only(args, {"person_id", "email", "from", "to", "kind", "state", "limit", "cursor"})
        given = _checked(given, ("from", "to"), {"kind": ABSENCE_KINDS, "state": ABSENCE_STATES})
        if "from" not in given and "to" not in given:
            raise Failure(
                "not_supported",
                "Lucca lists leaves for a date range only: give `from`, `to`, or both",
            )
        owner = await self._owner(given)
        if owner is False:
            return {"absences": [], "total": 0, "next_cursor": None}
        params = {
            "fields": "id,date,isAM,isActive,value,leaveAccountId,leavePeriodId,"
            "leavePeriod[id,ownerId,isConfirmed,logs[date,status]]",
            "date": self._range(given),
            "leavePeriod.ownerId": str(owner) if owner else "notequal,0",
        }
        if given.get("state") == "cancelled":
            params["isActive"] = "false"  # Lucca lists the live half days only, unless asked for the deleted ones
        rows = await self._held(
            f"leaves|{json.dumps(params, sort_keys=True)}",
            SNAPSHOT_TTL,
            lambda: self.lucca.scan_v3("/api/v3/leaves", params),
        )
        people = await self._people()
        absences = [
            a
            for a in self._absences(rows, people)
            if ("kind" not in given or a["kind"] == given["kind"])
            and ("state" not in given or a["state"] == given["state"])
        ]
        absences.sort(key=lambda a: (a["start_date"], int(str(a["id"]).split("-")[0]), str(a["id"])))
        page, total, cursor = self._page("list_absences", given, absences)
        return {"absences": scrub(page), "total": total, "next_cursor": cursor}

    @staticmethod
    def _range(given: dict[str, Any]) -> str:
        if "from" in given and "to" in given:
            return f"between,{given['from']},{given['to']}"
        return f"since,{given['from']}" if "from" in given else f"until,{given['to']}"

    def _absences(self, leaves: list[Row], people: dict[str, Row]) -> list[Row]:
        groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
        periods: dict[str, Row] = {}
        accounts: dict[str, set[str]] = defaultdict(set)
        for leave in leaves:
            period = leave.get("leavePeriod")
            pid = leave.get("leavePeriodId", period.get("id") if isinstance(period, dict) else None)
            account = leave.get("leaveAccountId")
            if pid is None or account is None or not isinstance(period, dict) or period.get("ownerId") is None:
                raise _unexpected("a leave without its period, owner or account")
            if leave.get("value") is not None:
                raise Failure(
                    "not_supported",
                    f"leave {leave.get('id')} is counted in hours (`value`): the profile's `days` cannot be "
                    "derived from it, nothing is approximated",
                )
            groups[(str(pid), str(account))].append(leave)
            periods[str(pid)] = period
            accounts[str(pid)].add(str(account))
        out: list[Row] = []
        for (pid, account), halves in groups.items():
            period = periods[pid]
            days = [_day(h.get("date"), "date") for h in halves]
            active = any(h.get("isActive", True) for h in halves)
            out.append(
                {
                    "id": pid if len(accounts[pid]) == 1 else f"{pid}-{account}",
                    "person": self._person(str(period["ownerId"]), people),
                    "kind": self._absence_kind(account),
                    "state": self._absence_state(period, active),
                    "start_date": min(days),
                    "end_date": max(days),
                    "days": _text_decimal(HALF_DAY * len(halves)),
                }
            )
        return out

    # ── leave balances ──

    async def list_leave_balances(self, **args: Any) -> Row:
        given = _only(args, {"person_id", "email", "kind", "as_of", "limit", "cursor"})
        _checked(given, ("as_of",), {"kind": BALANCE_KINDS})
        raise Failure(
            "not_supported",
            "Lucca's public API, as documented, has no read of a leave counter (accrued, taken, remaining): "
            "the leaves themselves are served by list_absences",
        )

    # ── movements ──

    async def list_movements(self, **args: Any) -> Row:
        given = _only(args, {"kind", "from", "to", "person_id", "limit", "cursor"})
        given = _checked(given, ("from", "to"), {"kind": MOVEMENT_KINDS})
        movements: list[Row] = []
        people = await self._people()
        for kind, field in (("arrival", "dtContractStart"), ("departure", "dtContractEnd")):
            if given.get("kind", kind) != kind:
                continue
            params = {"fields": f"id,name,mail,{field}", "formerEmployees": "true"}
            if "person_id" in given:
                params["id"] = given["person_id"]
            if "from" in given and "to" in given:
                params[field] = f"between,{given['from']},{given['to']}"
            elif "from" in given:
                params[field] = f"since,{given['from']}"
            elif "to" in given:
                params[field] = f"until,{given['to']}"
            elif kind == "departure":
                params[field] = "notequal,null"
            rows = await self._held(
                f"users|{json.dumps(params, sort_keys=True)}",
                SNAPSHOT_TTL,
                lambda params=params: self.lucca.scan_v3("/api/v3/users", params),  # type: ignore[misc]
            )
            for user in rows:
                if user.get("id") is None or user.get(field) is None:
                    continue
                effective = _day(user[field], field)
                if ("from" in given and effective < given["from"]) or ("to" in given and effective > given["to"]):
                    continue  # the filter is Lucca's; this is the second lock, on the date's own day
                if "person_id" in given and str(user["id"]) != given["person_id"]:
                    continue
                ident = str(user["id"])
                movements.append(
                    {
                        "id": f"{kind}-{ident}",
                        "person": self._person(ident, people, user.get("name")),
                        "kind": kind,
                        "effective_date": effective,
                    }
                )
        movements.sort(key=lambda m: (m["effective_date"], m["id"]))
        page, total, cursor = self._page("list_movements", given, movements)
        return {"movements": scrub(page), "total": total, "next_cursor": cursor}

    # ── pay variables ──

    def _pay_kind(self, nature: Row) -> str:
        mapped = self.pay_kinds.get(str(nature.get("id")))
        if mapped:
            return mapped
        category = nature.get("category")
        code = category.get("code") if isinstance(category, dict) else None
        return "bonus" if isinstance(code, str) and code.upper() == "BONUS" else "other"

    @staticmethod
    def _currency(nature: Row) -> str | None:
        codes = {
            e.get("currencyCode")
            for e in nature.get("establishments") or []
            if isinstance(e, dict) and isinstance(e.get("currencyCode"), str)
        }
        return next(iter(codes)) if len(codes) == 1 else None

    async def list_pay_variables(self, **args: Any) -> Row:
        given = _only(args, {"period", "person_id", "kind", "state", "limit", "cursor"})
        if "period" not in given:
            raise refused("`period` is required: a month written YYYY-MM")
        if not isinstance(given["period"], str) or not MONTH.match(given["period"]):
            raise refused("`period` is a month written YYYY-MM")
        given = _checked(given, (), {"kind": PAY_KINDS, "state": PAY_STATES})
        if "state" in given:
            raise Failure(
                "not_supported",
                "Lucca's variable items have no state (draft, validated, exported): it cannot be filtered on",
            )
        period = given["period"]
        params: dict[str, str] = {"sort": "-Period"}
        if "person_id" in given:
            params["OwnerIds"] = given["person_id"]

        def past(page: list[Row]) -> bool:
            """Newest period first: a page whose last item is before the month asked for ends the read."""
            last = page[-1].get("period") if page else None
            return isinstance(last, str) and last[:7] < period

        rows = await self._held(
            f"variables|{period}|{json.dumps(params, sort_keys=True)}",
            SNAPSHOT_TTL,
            lambda: self.lucca.scan_remuneration("/remuneration/api/variable-items", params, stop=past),
        )
        people = await self._people()
        variables = [v for row in rows if (v := self._variable(row, people, period)) is not None]
        variables = [v for v in variables if "kind" not in given or v["kind"] == given["kind"]]
        variables.sort(key=lambda v: (v["person"]["name"], int(v["id"])))
        page, total, cursor = self._page("list_pay_variables", given, variables)
        return {"variables": scrub(page), "total": total, "next_cursor": cursor}

    def _variable(self, item: Row, people: dict[str, Row], period: str) -> Row | None:
        if item.get("isDeleted"):
            return None
        stamp = item.get("period")
        if not isinstance(stamp, str) or not DATE.match(stamp[:10]):
            raise _unexpected("a variable item without its `period`")
        if stamp[:7] != period:
            return None
        nature, contract = item.get("nature"), item.get("workContract")
        if not isinstance(nature, dict) or not isinstance(contract, dict) or item.get("id") is None:
            raise _unexpected("a variable item without its nature, work contract or id")
        owner = contract.get("owner")
        if not isinstance(owner, dict) or owner.get("id") is None:
            raise _unexpected("a variable item whose work contract has no owner")
        amount = _decimal(item.get("amount"), "amount")
        out: Row = {
            "id": str(item["id"]),
            "person": self._person(str(owner["id"]), people, owner.get("name")),
            "period": period,
            "kind": self._pay_kind(nature),
            "state": "draft",
        }
        if isinstance(nature.get("name"), str):
            out["label"] = nature["name"]
        if nature.get("type") == "Amount":
            out.update(amount=_text_decimal(amount), unit="currency")
            currency = self._currency(nature)
            if currency:
                out["currency"] = currency
        elif nature.get("type") == "Number":
            out.update(quantity=_text_decimal(amount), unit="units")
        else:
            raise _unexpected(f"a variable nature of type `{nature.get('type')}`")
        return out
