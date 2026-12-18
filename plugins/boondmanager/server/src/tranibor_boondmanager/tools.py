# SPDX-License-Identifier: Apache-2.0
"""The operations of the time-billing, hr-admin and crm profiles, independent of MCP and of the engine.

Thirty-two tools: the nineteen of `time-billing/time-billing@1`, the three more of `hr-admin/hr-admin@1`
(`list_leave_balances`, `list_movements`, `list_pay_variables`; its `get_provider` and `list_absences` are the same
tools), and the ten more of `crm/crm@1` (its `get_provider` is the same tool), served by their own engine
(`CrmBackend`).

Each method validates its arguments (typed filters, bounded pages, dates, months, decimal amounts written as
text), calls the backend (`engines/base.py`) and returns a plain dict. The rules that hold whatever the engine is
live here:

- **Idempotence.** Every write takes `action_key`, the platform's key for one governed action (it never comes from
  the agent). A write without one is refused. The same key with the same call returns the first result and writes
  nothing (for `create_invoice_draft` with `created: false`); the same key with another call is
  `conflict: action_key_reused`. The memory lives in the process (the platform replays a call within an action,
  not days later); a failed write is not remembered. A replay after a restart is answered from the system: the
  draft carries the key (`Writer.draft_of_action`), and each write is idempotent by nature (a state already
  reached changes nothing).
- **No bank detail.** Nothing here takes or returns one; `refuse_bank_details` (app.py, on every call) and the
  closed shapes keep it that way.
- **Arithmetic is code.** A draft's line amounts and total are computed here, exactly, never by the caller.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from . import crm
from .engines.base import Backend, CrmBackend, InvoiceLine, NewInvoice
from .errors import Conflict, NotSupported, Refused
from .hr import BALANCE_KINDS, MOVEMENT_KINDS, PAY_KINDS, PAY_STATES
from .profile import (
    DEFAULT_PAGE,
    MAX_LINES,
    MAX_PAGE,
    MAX_TEXT,
    clean_output,
    decode_cursor,
    money,
    number,
    parse_amount,
    parse_date,
    parse_month,
)

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_KEY = re.compile(r"^[\x21-\x7e]{1,200}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_UNITS = ("day", "hour", "fixed_price")

PEOPLE_KINDS = ("employee", "freelance", "other")
PERSON_STATUS = ("active", "inactive")
PROJECT_STATUS = ("active", "closed")
ORDER_STATUS = ("draft", "active", "closed", "cancelled")
REPORT_STATE = ("draft", "submitted", "validated", "rejected")
DELIVERY_STATE = ("planned", "delivered", "accepted", "rejected")
INVOICE_STATE = ("draft", "issued", "paid", "cancelled")
#: What a caller may ask for (the HR profile has `parental`, the time-billing one does not); an absence is never
#: ANSWERED `parental`, because time-billing's closed shape has no such kind: see `list_absences`.
ABSENCE_KIND = ("paid_leave", "unpaid_leave", "sick", "time_off_in_lieu", "parental", "other")
ABSENCE_STATE = ("requested", "approved", "rejected", "cancelled")


def _text(value: object, name: str, *, limit: int = MAX_TEXT, required: bool = True) -> str:
    if not isinstance(value, str):
        raise Refused(f"{name} must be text")
    text = value.strip()
    if required and not text:
        raise Refused(f"{name} is required")
    if len(text) > limit:
        raise Refused(f"{name} is longer than {limit} characters")
    return text


def _identifier(value: object, name: str) -> str:
    text = _text(value, name, limit=64)
    if not _ID.match(text):
        raise Refused(f"{name} is not an identifier of the system: {text!r}")
    return text


def _optional_id(value: str | None, name: str) -> str | None:
    return None if value is None else _identifier(value, name)


def _choice(value: str | None, name: str, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if value not in allowed:
        raise Refused(f"{name} must be one of {', '.join(allowed)}, got {value!r}")
    return value


_CODE = re.compile(r"^[0-9]{1,9}$")


def _code(value: str | None, name: str) -> str | None:
    """A code of the system's own dictionary (a status, an activity type): digits, as the records show it."""
    if value is None:
        return None
    text = _text(value, name, limit=9)
    if not _CODE.match(text):
        raise Refused(f"{name} is not a code of the system: {text!r}")
    return text


def _today() -> date:
    return datetime.now(UTC).date()


def _paging(limit: int, cursor: str | None) -> tuple[int, int]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE:
        raise Refused(f"limit must be between 1 and {MAX_PAGE}")
    return limit, decode_cursor(cursor) if cursor else 0


def _page(page: Any, key: str) -> dict[str, Any]:
    return {key: page.items, "total": page.total, "next_cursor": page.next_cursor}


def _hr_page(page: Any, key: str) -> dict[str, Any]:
    """A page of an HR read, through the output lock: no bank-named key, no IBAN-shaped text, no pay-named field."""
    answer: dict[str, Any] = clean_output(_page(page, key), key)
    return answer


@dataclass
class _Done:
    operation: str
    fingerprint: str
    result: dict[str, Any]


class TimeBillingTools:
    def __init__(self, backend: Backend, crm_backend: CrmBackend | None = None) -> None:
        self.backend = backend
        self._crm = crm_backend
        self._done: dict[str, _Done] = {}
        self._lock = asyncio.Lock()

    # ─────────────────────────── the idempotent write ───────────────────────────

    async def _write(
        self,
        operation: str,
        action_key: str | None,
        arguments: dict[str, Any],
        perform: Callable[[], Awaitable[dict[str, Any]]],
        *,
        replayed: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if action_key is None or not _KEY.match(action_key):
            raise Refused(
                f"{operation} needs an action_key, the platform's idempotency key (1 to 200 visible characters)"
            )
        fingerprint = json.dumps(arguments, sort_keys=True, default=str)
        async with self._lock:
            seen = self._done.get(action_key)
            if seen is not None:
                if (seen.operation, seen.fingerprint) != (operation, fingerprint):
                    raise Conflict(
                        f"action_key_reused: {action_key!r} was already used for another call; nothing was written"
                    )
                first = copy.deepcopy(seen.result)
                return replayed(first) if replayed else first
            result = await perform()
            self._done[action_key] = _Done(operation, fingerprint, copy.deepcopy(result))
            return result

    # ─────────────────────────── reads ───────────────────────────

    async def get_provider(self) -> dict[str, Any]:
        return self.backend.describe()

    async def list_people(
        self,
        name: str | None = None,
        email: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        if email is not None and not _EMAIL.match(_text(email, "email", limit=254)):
            raise Refused("email is not an address")
        page = await self.backend.list_people(
            name=_text(name, "name", limit=200) if name is not None else None,
            email=email,
            status=_choice(status, "status", PERSON_STATUS),
            kind=_choice(kind, "kind", PEOPLE_KINDS),
            limit=limit,
            offset=offset,
        )
        return _page(page, "people")

    async def get_person(self, person_id: str) -> dict[str, Any]:
        return {"person": await self.backend.get_person(_identifier(person_id, "person_id"))}

    async def list_projects(
        self,
        client_id: str | None = None,
        status: str | None = None,
        person_id: str | None = None,
        name: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_projects(
            client_id=_optional_id(client_id, "client_id"),
            status=_choice(status, "status", PROJECT_STATUS),
            person_id=_optional_id(person_id, "person_id"),
            name=_text(name, "name", limit=200) if name is not None else None,
            limit=limit,
            offset=offset,
        )
        return _page(page, "projects")

    async def get_project(self, project_id: str) -> dict[str, Any]:
        return {"project": await self.backend.get_project(_identifier(project_id, "project_id"))}

    async def list_orders(
        self,
        project_id: str | None = None,
        client_id: str | None = None,
        status: str | None = None,
        with_remaining_only: bool = False,
        customer_po_reference: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_orders(
            project_id=_optional_id(project_id, "project_id"),
            client_id=_optional_id(client_id, "client_id"),
            status=_choice(status, "status", ORDER_STATUS),
            with_remaining_only=bool(with_remaining_only),
            customer_po_reference=_text(customer_po_reference, "customer_po_reference", limit=200)
            if customer_po_reference is not None
            else None,
            limit=limit,
            offset=offset,
        )
        return _page(page, "orders")

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return {"order": await self.backend.get_order(_identifier(order_id, "order_id"))}

    async def list_timesheets(
        self,
        month: str | None = None,
        person_id: str | None = None,
        project_id: str | None = None,
        state: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if month is None:
            raise Refused("month is required (YYYY-MM)")
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_timesheets(
            month=parse_month(month, "month"),
            person_id=_optional_id(person_id, "person_id"),
            project_id=_optional_id(project_id, "project_id"),
            state=_choice(state, "state", REPORT_STATE),
            limit=limit,
            offset=offset,
        )
        return _page(page, "timesheets")

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]:
        return {"timesheet": await self.backend.get_timesheet(_identifier(timesheet_id, "timesheet_id"))}

    async def list_deliveries(
        self,
        order_id: str | None = None,
        project_id: str | None = None,
        state: str | None = None,
        delivered_from: str | None = None,
        delivered_to: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_deliveries(
            order_id=_optional_id(order_id, "order_id"),
            project_id=_optional_id(project_id, "project_id"),
            state=_choice(state, "state", DELIVERY_STATE),
            delivered_from=parse_date(delivered_from, "delivered_from") if delivered_from else None,
            delivered_to=parse_date(delivered_to, "delivered_to") if delivered_to else None,
            limit=limit,
            offset=offset,
        )
        return _page(page, "deliveries")

    async def list_invoices(
        self,
        client_id: str | None = None,
        order_id: str | None = None,
        project_id: str | None = None,
        period: str | None = None,
        state: str | None = None,
        number: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_invoices(
            client_id=_optional_id(client_id, "client_id"),
            order_id=_optional_id(order_id, "order_id"),
            project_id=_optional_id(project_id, "project_id"),
            period=parse_month(period, "period") if period is not None else None,
            state=_choice(state, "state", INVOICE_STATE),
            number=_text(number, "number", limit=100) if number is not None else None,
            limit=limit,
            offset=offset,
        )
        return _page(page, "invoices")

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        return {"invoice": await self.backend.get_invoice(_identifier(invoice_id, "invoice_id"))}

    async def list_absences(
        self,
        person_id: str | None = None,
        email: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """The absences that OVERLAP `from`..`to` (the HR profile's reading; time-billing's said "by start date")."""
        limit, offset = _paging(limit, cursor)
        if email is not None and not _EMAIL.match(_text(email, "email", limit=254)):
            raise Refused("email is not an address")
        start = parse_date(from_, "from") if from_ else None
        end = parse_date(to, "to") if to else None
        if start and end and start > end:
            raise Refused("from is after to")
        if _choice(kind, "kind", ABSENCE_KIND) == "parental":
            raise NotSupported(
                "list_absences: BoondManager's absence types are a tenant's own names and are served as "
                "paid_leave, unpaid_leave, sick, time_off_in_lieu or other; no absence is answered `parental`, "
                "and nothing was approximated"
            )
        page = await self.backend.list_absences(
            person_id=_optional_id(person_id, "person_id"),
            email=email,
            start=start,
            end=end,
            kind=kind,
            state=_choice(state, "state", ABSENCE_STATE),
            limit=limit,
            offset=offset,
        )
        return _hr_page(page, "absences")

    async def list_leave_balances(
        self,
        person_id: str | None = None,
        email: str | None = None,
        kind: str | None = None,
        as_of: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Always `not_supported`, after the arguments are checked: nothing is read, nothing is invented."""
        _paging(limit, cursor)
        _optional_id(person_id, "person_id")
        if email is not None and not _EMAIL.match(_text(email, "email", limit=254)):
            raise Refused("email is not an address")
        _choice(kind, "kind", BALANCE_KINDS)
        if as_of is not None:
            parse_date(as_of, "as_of")
        raise NotSupported(
            "list_leave_balances: BoondManager has no read of a leave counter (accrued, taken, remaining) that this "
            "server could prove on a real tenant: the leaves themselves are served by list_absences, and nothing "
            "was approximated"
        )

    async def list_movements(
        self,
        kind: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        person_id: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        start = parse_date(from_, "from") if from_ else None
        end = parse_date(to, "to") if to else None
        if start and end and start > end:
            raise Refused("from is after to")
        page = await self.backend.list_movements(
            kind=_choice(kind, "kind", MOVEMENT_KINDS),
            start=start,
            end=end,
            person_id=_optional_id(person_id, "person_id"),
            limit=limit,
            offset=offset,
        )
        return _hr_page(page, "movements")

    async def list_pay_variables(
        self,
        period: str,
        person_id: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        month = parse_month(period, "period")
        if _choice(state, "state", PAY_STATES) is not None:
            raise NotSupported(
                "list_pay_variables: BoondManager has no state on a paid advantage (draft, validated or exported), "
                "so it cannot be filtered on; every variable reads `draft`, the most cautious value of the profile, "
                "which here means only that BoondManager does not say"
            )
        page = await self.backend.list_pay_variables(
            period=month,
            person_id=_optional_id(person_id, "person_id"),
            kind=_choice(kind, "kind", PAY_KINDS),
            limit=limit,
            offset=offset,
        )
        return _hr_page(page, "variables")

    async def list_expense_lines(
        self,
        person_id: str | None = None,
        report_id: str | None = None,
        project_id: str | None = None,
        state: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        rebillable: bool | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.backend.list_expense_lines(
            person_id=_optional_id(person_id, "person_id"),
            report_id=_optional_id(report_id, "report_id"),
            project_id=_optional_id(project_id, "project_id"),
            state=_choice(state, "state", REPORT_STATE),
            start=parse_date(from_, "from") if from_ else None,
            end=parse_date(to, "to") if to else None,
            rebillable=rebillable,
            limit=limit,
            offset=offset,
        )
        return _page(page, "expense_lines")

    # ─────────────────────────── writes ───────────────────────────

    async def create_invoice_draft(
        self,
        order_id: str,
        lines: list[dict[str, str]],
        period: str | None = None,
        reference: str | None = None,
        note: str | None = None,
        action_key: str | None = None,
    ) -> dict[str, Any]:
        oid = _identifier(order_id, "order_id")
        month = parse_month(period, "period") if period is not None else None
        ref = _text(reference, "reference", limit=200, required=False) if reference is not None else None
        remark = _text(note, "note", limit=MAX_TEXT, required=False) if note is not None else None
        built = _invoice_lines(lines)
        new = NewInvoice(order_id=oid, period=month, reference=ref or None, note=remark or None, lines=built)

        async def perform() -> dict[str, Any]:
            if (earlier := await self.backend.draft_of_action(oid, str(action_key))) is not None:
                return {"invoice_id": earlier["id"], "created": False, "invoice": earlier}
            existing = await self.backend.drafts_of(oid, month)
            if existing:
                raise Conflict(
                    f"draft_exists: order {oid} already has the draft {existing[0]['id']}"
                    + (f" for {month}" if month else "")
                )
            invoice = await self.backend.create_invoice_draft(new, action_key=str(action_key))
            return {"invoice_id": invoice["id"], "created": True, "invoice": invoice}

        def replayed(first: dict[str, Any]) -> dict[str, Any]:
            first["created"] = False
            return first

        return await self._write(
            "create_invoice_draft",
            action_key,
            {"order_id": oid, "period": month, "reference": ref, "note": remark, "lines": [vars(x) for x in built]},
            perform,
            replayed=replayed,
        )

    async def discard_invoice_draft(
        self, invoice_id: str, reason: str | None = None, action_key: str | None = None
    ) -> dict[str, Any]:
        iid = _identifier(invoice_id, "invoice_id")
        why = _text(reason, "reason", limit=500, required=False) if reason is not None else None

        async def perform() -> dict[str, Any]:
            return await self.backend.discard_invoice_draft(iid, why or None)

        return await self._write("discard_invoice_draft", action_key, {"invoice_id": iid, "reason": why}, perform)

    async def _decide(
        self,
        operation: str,
        target: Literal["validated", "rejected", "submitted"],
        expense_line_id: str,
        comment: str | None,
        action_key: str | None,
    ) -> dict[str, Any]:
        lid = _identifier(expense_line_id, "expense_line_id")

        async def perform() -> dict[str, Any]:
            return await self.backend.decide_expense_line(lid, target, comment or None)

        return await self._write(operation, action_key, {"expense_line_id": lid, "comment": comment}, perform)

    async def validate_expense_line(
        self, expense_line_id: str, comment: str | None = None, action_key: str | None = None
    ) -> dict[str, Any]:
        note = _text(comment, "comment", limit=500, required=False) if comment is not None else None
        return await self._decide("validate_expense_line", "validated", expense_line_id, note, action_key)

    async def reject_expense_line(
        self, expense_line_id: str, comment: str | None = None, action_key: str | None = None
    ) -> dict[str, Any]:
        if comment is None or not str(comment).strip():
            raise Refused("comment_required: a rejection says why (the comment is shown to the person)")
        return await self._decide(
            "reject_expense_line", "rejected", expense_line_id, _text(comment, "comment", limit=500), action_key
        )

    async def reopen_expense_line(
        self, expense_line_id: str, reason: str | None = None, action_key: str | None = None
    ) -> dict[str, Any]:
        note = _text(reason, "reason", limit=500, required=False) if reason is not None else None
        return await self._decide("reopen_expense_line", "submitted", expense_line_id, note, action_key)

    # ─────────────────────────── crm/crm@1 ───────────────────────────

    @property
    def crm(self) -> CrmBackend:
        if self._crm is None:
            raise NotSupported("this server serves no CRM")
        return self._crm

    async def list_companies(
        self,
        name: str | None = None,
        status_code: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        page = await self.crm.list_companies(
            name=_text(name, "name", limit=200) if name is not None else None,
            status_code=_code(status_code, "status_code"),
            limit=limit,
            offset=offset,
        )
        return _page(page, "companies")

    async def get_company(self, company_id: str) -> dict[str, Any]:
        return {"company": await self.crm.get_company(_identifier(company_id, "company_id"))}

    async def list_contacts(
        self,
        company_id: str | None = None,
        name: str | None = None,
        email: str | None = None,
        status_code: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        if email is not None and not _EMAIL.match(_text(email, "email", limit=254)):
            raise Refused("email is not an address")
        page = await self.crm.list_contacts(
            company_id=_optional_id(company_id, "company_id"),
            name=_text(name, "name", limit=200) if name is not None else None,
            email=email.strip() if email is not None else None,
            status_code=_code(status_code, "status_code"),
            limit=limit,
            offset=offset,
        )
        return _page(page, "contacts")

    async def get_contact(self, contact_id: str) -> dict[str, Any]:
        return {"contact": await self.crm.get_contact(_identifier(contact_id, "contact_id"))}

    async def list_opportunities(
        self,
        company_id: str | None = None,
        contact_id: str | None = None,
        outcome: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        start = parse_date(from_, "from") if from_ else None
        end = parse_date(to, "to") if to else None
        if start and end and start > end:
            raise Refused("from is after to")
        page = await self.crm.list_opportunities(
            company_id=_optional_id(company_id, "company_id"),
            contact_id=_optional_id(contact_id, "contact_id"),
            outcome=_choice(outcome, "outcome", crm.OUTCOMES),
            start=start,
            end=end,
            limit=limit,
            offset=offset,
        )
        return _page(page, "opportunities")

    async def get_opportunity(self, opportunity_id: str) -> dict[str, Any]:
        return {"opportunity": await self.crm.get_opportunity(_identifier(opportunity_id, "opportunity_id"))}

    async def list_activities(
        self,
        company_id: str | None = None,
        contact_id: str | None = None,
        opportunity_id: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        type_id: str | None = None,
        limit: int = DEFAULT_PAGE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        scopes = [
            (kind, _identifier(value, f"{kind}_id"))
            for kind, value in (("company", company_id), ("contact", contact_id), ("opportunity", opportunity_id))
            if value is not None
        ]
        if len(scopes) != 1:
            raise Refused("one_scope: give exactly one of company_id, contact_id, opportunity_id")
        start = parse_date(from_, "from") if from_ else None
        end = parse_date(to, "to") if to else None
        if start and end and start > end:
            raise Refused("from is after to")
        page = await self.crm.list_activities(
            scope=scopes[0],
            start=start,
            end=end,
            type_id=_code(type_id, "type_id"),
            limit=limit,
            offset=offset,
        )
        return _page(page, "activities")

    async def list_activity_types(
        self, about: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        limit, offset = _paging(limit, cursor)
        kind = _choice(about, "about", crm.CRM_SUBJECTS)
        page = await self.crm.list_activity_types(about=str(kind), limit=limit, offset=offset)
        return _page(page, "activity_types")

    async def log_activity(
        self,
        about: str,
        about_id: str,
        type_id: str,
        text: str,
        date: str | None = None,
        title: str | None = None,
        action_key: str | None = None,
    ) -> dict[str, Any]:
        kind = str(_choice(about, "about", crm.CRM_SUBJECTS))
        record = _identifier(about_id, "about_id")
        code = str(_code(type_id, "type_id"))
        if not isinstance(text, str) or not text.strip():
            raise Refused("text_required: an activity needs its text")
        body = _text(text, "text", limit=crm.MAX_BODY)
        heading = _text(title, "title", limit=crm.MAX_TITLE, required=False) or None if title is not None else None
        day = parse_date(date, "date") if date is not None else _today()

        async def perform() -> dict[str, Any]:
            if (earlier := await self.crm.activity_of_action(kind, record, str(action_key))) is not None:
                return {"activity_id": earlier["id"], "created": False, "activity": earlier}
            activity = await self.crm.log_activity(
                about=kind, about_id=record, type_id=code, day=day, title=heading, text=body, action_key=str(action_key)
            )
            return {"activity_id": activity["id"], "created": True, "activity": activity}

        def replayed(first: dict[str, Any]) -> dict[str, Any]:
            first["created"] = False
            return first

        return await self._write(
            "log_activity",
            action_key,
            {"about": kind, "about_id": record, "type_id": code, "date": day, "title": heading, "text": body},
            perform,
            replayed=replayed,
        )

    async def delete_activity(
        self, activity_id: str, reason: str | None = None, action_key: str | None = None
    ) -> dict[str, Any]:
        aid = _identifier(activity_id, "activity_id")
        why = _text(reason, "reason", limit=500, required=False) if reason is not None else None

        async def perform() -> dict[str, Any]:
            return await self.crm.delete_activity(aid)

        return await self._write("delete_activity", action_key, {"activity_id": aid, "reason": why}, perform)


def _invoice_lines(lines: object) -> list[InvoiceLine]:
    if not isinstance(lines, list) or not lines:
        raise Refused("no_lines: a draft invoice needs at least one line")
    if len(lines) > MAX_LINES:
        raise Refused(f"lines holds at most {MAX_LINES} lines")
    allowed = {
        "description",
        "quantity",
        "unit",
        "unit_price",
        "person_id",
        "timesheet_id",
        "delivery_id",
        "expense_line_id",
    }
    built: list[InvoiceLine] = []
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict) or not {"description", "quantity", "unit", "unit_price"} <= set(line):
            raise Refused(f"line {index} needs description, quantity, unit and unit_price")
        if unknown := sorted(set(line) - allowed):
            raise Refused(f"line {index}: unknown field {unknown[0]!r}")
        unit = line["unit"]
        if unit not in _UNITS:
            raise Refused(f"line {index} unit must be one of {', '.join(_UNITS)}")
        quantity = parse_amount(line["quantity"], f"line {index} quantity", positive=True)
        price = parse_amount(line["unit_price"], f"line {index} unit_price", positive=False)
        built.append(
            InvoiceLine(
                description=_text(line["description"], f"line {index} description", limit=500),
                quantity=number(quantity),
                unit=unit,
                unit_price=money(price),
                amount=money(quantity * price),
                person_id=_optional_id(line.get("person_id"), f"line {index} person_id"),
                timesheet_id=_optional_id(line.get("timesheet_id"), f"line {index} timesheet_id"),
                delivery_id=_optional_id(line.get("delivery_id"), f"line {index} delivery_id"),
                expense_line_id=_optional_id(line.get("expense_line_id"), f"line {index} expense_line_id"),
            )
        )
    return built


__all__ = ["TimeBillingTools"]
