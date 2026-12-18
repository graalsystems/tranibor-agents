# SPDX-License-Identifier: Apache-2.0
"""BoondManager rows (`rows.py`) to the shapes of the time-billing profile.

Pure functions.
Each takes the row and the related rows it needs (the engine fetches them) and returns a plain dict that
`profiles/time-billing.yaml` accepts. Amounts are text with a decimal point; nothing is a float. No function
reads a bank detail: an invoice row carries `bank_detail_*` columns and the mapping never looks at them.

What BoondManager does not say, or says in a tenant's own dictionary, is a constant here, written down in
PROFILE.md ("What the mapping assumes"): the resource states, the order and invoice state codes, the currency
codes, the absence kinds. A code this module does not know is `NotSupported`, never a guess.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from .errors import NotSupported
from .profile import money, number

Row = Mapping[str, Any]

#: Boond `typeOf` of a resource (dictionary `setting.typeOf.resource`).
RESOURCE_KIND = {0: "employee", 1: "freelance"}
#: Order states (`setting.state.order`), as a production tenant numbers them (measured 2026-12-18): 0 archived,
#: 1 current, and no other code. A tenant's dictionary is its own: `BOOND_ORDER_STATES` replaces this map.
ORDER_STATUS: Mapping[int, str] = {0: "closed", 1: "active"}
#: Invoice states (`setting.state.invoice`), measured the same day: 0 edited, 1 transmitted to the client, 2 UNPAID,
#: 3 paid, 4 followed up, 6 cancelled with a credit note, 10 pro forma. Unpaid and followed up are still `issued`;
#: a pro forma is no invoice yet, so `draft` (it is never discarded: only code 0, the state this server creates,
#: is). `BOOND_INVOICE_STATES` replaces this map.
INVOICE_STATE: Mapping[int, str] = {
    0: "draft",
    1: "issued",
    2: "issued",
    3: "paid",
    4: "issued",
    6: "cancelled",
    10: "draft",
}
#: The invoice state code a draft is created in, and the only one this server discards or counts as its draft.
DRAFT_INVOICE_CODE = 0
#: Boond currency codes (`setting.currency`, each with its `iso`), as a production tenant declares them (measured
#: 2026-12-18): an invoice of that tenant is in USD, so EUR alone failed every listing that held one.
CURRENCY = {0: "EUR", 1: "USD", 2: "GBP", 3: "CHF", 4: "COP", 5: "BRL", 6: "MXN"}
#: Report states, the one vocabulary of timesheets, expenses reports and absences reports.
REPORT_STATE = {
    "savedAndNoValidation": "draft",
    "waitingForValidation": "submitted",
    "validated": "validated",
    "rejected": "rejected",
}
ABSENCE_STATE = {
    "savedAndNoValidation": "requested",
    "waitingForValidation": "requested",
    "validated": "approved",
    "rejected": "rejected",
}


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _amount(value: Any) -> str:
    """A Boond number (a float in JSON) as exact text, two decimals."""
    return money(Decimal(str(value if value is not None else 0)))


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _day(value: Any) -> str | None:
    """`2026-05-19` out of a date or a timestamp, else `None`."""
    text = _text(value)
    return text[:10] if text and len(text) >= 10 and text[4] == "-" else None


def currency(code: Any) -> str:
    key = _int(code) if code is not None else 0
    known = CURRENCY.get(key) if key is not None else None
    if known is None:
        raise NotSupported(f"currency code {code!r} has no ISO code known to this server (known: {CURRENCY})")
    return known


def full_name(row: Row | None, *, first: str = "first_name", last: str = "last_name") -> str:
    if row is None:
        return ""
    return " ".join(part for part in (_text(row.get(first)), _text(row.get(last))) if part)


def person_ref(identifier: Any, name: str = "", email: str | None = None) -> dict[str, Any]:
    ref: dict[str, Any] = {"id": str(identifier), "name": name or str(identifier)}
    if email:
        ref["email"] = email
    return ref


def person_ref_of(row: Row | None, identifier: Any) -> dict[str, Any] | None:
    if identifier is None:
        return None
    if row is None:
        return person_ref(identifier)
    return person_ref(identifier, full_name(row), _text(row.get("email1")))


def person(row: Row, inactive_states: Iterable[int]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "name": full_name(row) or str(row["id"]),
        "status": "inactive" if _int(row.get("state")) in set(inactive_states) else "active",
        "kind": RESOURCE_KIND.get(_int(row.get("type_of")) or 0 if row.get("type_of") is not None else -1, "other"),
    }
    if email := _text(row.get("email1")):
        out["email"] = email
    if role := _text(row.get("title")):
        out["role"] = role
    return out


def project(row: Row, company: Row | None, manager: Row | None, today: date) -> dict[str, Any]:
    end = _day(row.get("end_date"))
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "name": _text(row.get("title")) or _text(row.get("reference")) or str(row["id"]),
        # Boond's project state is a tenant dictionary; the profile's two values follow the dates.
        "status": "closed" if end and end < today.isoformat() else "active",
        "client_id": str(row["company_id"]) if row.get("company_id") is not None else "",
    }
    if company is not None and (name := _text(company.get("name"))):
        out["client_name"] = name
    if start := _day(row.get("start_date")):
        out["start_date"] = start
    if end:
        out["end_date"] = end
    if row.get("main_manager_id") is not None:
        out["manager"] = person_ref_of(manager, row["main_manager_id"])
    return out


def codes_of(states: Mapping[int, str], value: str) -> list[int]:
    """The state codes that map to a profile value, for BoondManager's `states[]` filter."""
    return sorted(code for code, mapped in states.items() if mapped == value)


def order(
    row: Row, project_row: Row | None, company: Row | None, states: Mapping[int, str] = ORDER_STATUS
) -> dict[str, Any]:
    state = _int(row.get("state"))
    if state is None or state not in states:
        raise NotSupported(
            f"order state code {state!r} is not one this server knows (known: {dict(states)}); "
            "the administrator maps it in `order_states`"
        )
    ordered = _decimal(row.get("turnover_ordered_excluding_tax"))
    invoiced = _decimal(row.get("turnover_invoiced_excluding_tax"))
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]) if row.get("project_id") is not None else "",
        "status": states[state],
        "currency": currency(project_row.get("currency") if project_row else None),
        "ordered_amount": money(ordered),
        "invoiced_amount": money(invoiced),
        # Computed here, exactly: the caller's arithmetic, and the system's cached `delta`, are not trusted.
        "remaining_amount": money(ordered - invoiced),
    }
    if project_row is not None and project_row.get("company_id") is not None:
        out["client_id"] = str(project_row["company_id"])
    if company is not None and (name := _text(company.get("name"))):
        out["client_name"] = name
    if reference := _text(row.get("number")):
        out["reference"] = reference
    if po := _text(row.get("reference")):
        out["customer_po_reference"] = po
    if title := _text(project_row.get("title") if project_row else None) or _text(
        project_row.get("reference") if project_row else None
    ):
        out["title"] = title
    if start := _day(row.get("date")):
        out["start_date"] = start
    return out


def invoice(
    row: Row,
    order_row: Row | None,
    project_row: Row | None,
    company: Row | None,
    states: Mapping[int, str] = INVOICE_STATE,
) -> dict[str, Any]:
    state = _int(row.get("state"))
    if state is None or state not in states:
        raise NotSupported(
            f"invoice state code {state!r} is not one this server knows (known: {dict(states)}); "
            "the administrator maps it in `invoice_states`"
        )
    # A credit note is negative whether the system stores it signed (the simulator does) or not.
    credit = bool(row.get("is_credit_note"))
    excl = _decimal(row.get("turnover_invoiced_excluding_tax"))
    incl = _decimal(row.get("turnover_invoiced_including_tax"))
    if credit:
        excl, incl = -abs(excl), -abs(incl)
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "client_id": str(project_row["company_id"]) if project_row and project_row.get("company_id") else "",
        "state": states[state],
        "currency": currency(row.get("currency")),
        "total_excl_tax": money(excl),
        "total_incl_tax": money(incl),
        "tax_amount": money(incl - excl),
    }
    if states[state] != "draft" and (number_ := _text(row.get("reference"))):
        out["number"] = number_
    if company is not None and (name := _text(company.get("name"))):
        out["client_name"] = name
    if order_row is not None:
        out["order_id"] = str(order_row["id"])
    if project_row is not None:
        out["project_id"] = str(project_row["id"])
    if period := (_day(row.get("start_date")) or "")[:7]:
        out["period"] = period
    if states[state] != "draft" and (issued := _day(row.get("date"))):
        out["issue_date"] = issued
    if due := _day(row.get("expected_payment_date")):
        out["due_date"] = due
    return out


def timesheet_lines(times: Iterable[Row]) -> list[dict[str, Any]]:
    """The daily lines of a report, from its time rows (`/times`): one per row, by date."""
    lines = []
    for row in times:
        activity = _text(row.get("work_unit_type__activity_type"))
        line: dict[str, Any] = {
            "date": _day(row.get("start_date")) or "",
            "kind": "absence" if activity == "absence" else "work" if activity == "production" else "other",
            "days": number(_decimal(row.get("duration"))),
        }
        if row.get("project_id") is not None:
            line["project_id"] = str(row["project_id"])
        lines.append(line)
    return sorted(lines, key=lambda line: (line["date"], line.get("project_id", "")))


def timesheet(row: Row, owner: Row | None, times: Iterable[Row], *, with_lines: bool) -> dict[str, Any]:
    state = REPORT_STATE.get(str(row.get("state")))
    if state is None:
        raise NotSupported(f"timesheet state {row.get('state')!r} is not one this server knows")
    times = list(times)
    lines = timesheet_lines(times)
    worked = sum((Decimal(line["days"]) for line in lines if line["kind"] != "absence"), Decimal(0))
    absent = sum((Decimal(line["days"]) for line in lines if line["kind"] == "absence"), Decimal(0))
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "person": person_ref_of(owner, row.get("resource_id")) or person_ref("unknown"),
        "month": str(row.get("term")),
        "state": state,
        "days_worked": number(worked),
        "days_absent": number(absent),
    }
    if with_lines:
        out["lines"] = lines
    return out


def absence(row: Row, owner_row: Row | None = None) -> dict[str, Any]:
    """An absence of the profile. `owner_row` (the person's resource row) gives the work e-mail, the join key of the
    HR profile; without it the person carries an id and a name only. Only the dates, the days, the state and a kind
    leave: the type's name and the title are read to choose the kind and are never returned (a sick leave carries
    no reason)."""
    state = ABSENCE_STATE.get(str(row.get("absences_report__state")))
    if state is None:
        raise NotSupported(f"absence report state {row.get('absences_report__state')!r} is not one this server knows")
    label = (_text(row.get("work_unit_type__name")) or _text(row.get("title")) or "").lower()
    kind = "other"
    if "unpaid" in label or "without pay" in label:
        kind = "unpaid_leave"
    elif "sick" in label:
        kind = "sick"
    elif "lieu" in label or "rtt" in label:
        kind = "time_off_in_lieu"
    elif "paid" in label or "leave" in label:
        kind = "paid_leave"
    owner = person_ref(
        row.get("absences_report__resource__id"),
        full_name(
            {
                "first_name": row.get("absences_report__resource__first_name"),
                "last_name": row.get("absences_report__resource__last_name"),
            }
        )
        or full_name(owner_row),
        _text((owner_row or {}).get("email1")),
    )
    return {
        "id": str(row["id"]),
        "person": owner,
        "kind": kind,
        "state": state,
        "start_date": _day(row.get("start_date")) or "",
        "end_date": _day(row.get("end_date")) or "",
        "days": number(_decimal(row.get("duration"))),
    }


def expense_line_id(report_id: Any, line_id: Any) -> str:
    """`<report>:<line>`: a line has no detail route in BoondManager, and a decision is taken on its report."""
    return f"{report_id}:{line_id}"


def split_expense_line_id(identifier: str) -> tuple[str, str]:
    report, _, line = identifier.partition(":")
    return report, line


def expense_line(row: Row, *, has_receipt: bool) -> dict[str, Any]:
    state = REPORT_STATE.get(str(row.get("expenses_report__state")))
    if state is None:
        raise NotSupported(f"expenses report state {row.get('expenses_report__state')!r} is not one this server knows")
    report_id = row.get("expenses_report__id")
    out: dict[str, Any] = {
        "id": expense_line_id(report_id, row["id"]),
        "report_id": str(report_id),
        "person": person_ref(
            row.get("expenses_report__resource__id"),
            full_name(
                {
                    "first_name": row.get("expenses_report__resource__first_name"),
                    "last_name": row.get("expenses_report__resource__last_name"),
                }
            ),
        ),
        "date": _day(row.get("start_date")) or "",
        "category": _text(row.get("expense_type__name")) or "other",
        "amount": _amount(row.get("amount_including_tax")),
        "currency": currency(row.get("currency")),
        "state": state,
        "has_receipt": has_receipt,
        "rebillable": bool(row.get("reinvoiced")),
    }
    if row.get("tax") is not None:
        out["vat_amount"] = _amount(row.get("tax"))
    if row.get("project__id") is not None:
        out["project_id"] = str(row["project__id"])
    if title := _text(row.get("title")):
        out["description"] = title
    return out
