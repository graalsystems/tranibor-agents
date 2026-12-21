# SPDX-License-Identifier: Apache-2.0
"""The rules that hold whatever the engine is (PROFILE.md): pages, cursors, amounts, dates, bank details.

Nothing here knows BoondManager. An engine maps its own records to the profile's shapes (plain dicts that
`tests/test_profile_conformance.py` checks against the profiles it implements); the tools (`tools.py`)
validate a call against these rules before an engine sees it.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .errors import BackendError, Refused

MAX_PAGE = 100
DEFAULT_PAGE = 100
MAX_TEXT = 2000
MAX_LINES = 100

READS = (
    "get_provider",
    "list_people",
    "get_person",
    "list_projects",
    "get_project",
    "list_orders",
    "get_order",
    "list_timesheets",
    "get_timesheet",
    "list_deliveries",
    "list_invoices",
    "get_invoice",
    "list_absences",
    "list_expense_lines",
    # The reads of `hr-admin/hr-admin@1` that `time-billing/time-billing@1` does not have (`get_provider` and
    # `list_absences` are in both, and are one tool each).
    "list_leave_balances",
    "list_movements",
    "list_pay_variables",
    # The reads of `crm/crm@1` (its `get_provider` is the same tool).
    "list_companies",
    "get_company",
    "list_contacts",
    "get_contact",
    "list_opportunities",
    "get_opportunity",
    "list_activities",
    "list_activity_types",
    # The read of `expenses/expenses@1` (its `get_provider` is the same tool).
    "list_expense_types",
    # The reads of `purchases/purchases@1` (its `get_provider` is the same tool).
    "get_purchase_settings",
    "list_card_purchases",
)
WRITES = (
    "create_invoice_draft",
    "discard_invoice_draft",
    "validate_expense_line",
    "reject_expense_line",
    "reopen_expense_line",
    "log_activity",
    "delete_activity",
    # The write of `expenses/expenses@1`.
    "record_card_expenses",
    # The writes of `purchases/purchases@1`.
    "open_card_purchase",
    "record_card_month",
)
OPERATIONS = (*READS, *WRITES)

# A name that says "bank detail", in any argument name or field name of a call (PROFILE.md, "Rules").
_BANK_NAME = re.compile(
    "|".join(
        (
            "iban",
            "swift",
            "bank",
            "(^|[_ -])bic($|[_ -])",
            "account[_ -]?(number|no|holder)",
            "routing",
            "sort[_ -]?code",
            "(^|[_ -])bsb($|[_ -])",
            "payment[_ -]?(detail|instruction)",
        )
    ),
    re.IGNORECASE,
)
# A value shaped like an IBAN (two letters, two digits, 11 to 30 more characters), valid or not.
_IBAN_SHAPE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?:[ -]?[A-Za-z0-9]){11,30}(?![A-Za-z0-9])")

# The platform's idempotency key: an opaque hash the platform fills, never a text a person wrote. One key in
# eighteen starts with two letters and two digits and is IBAN-shaped, so its value is not read for one; its
# name still is.
OPAQUE_ARGUMENTS = frozenset({"action_key"})


def refuse_bank_details(value: Any, where: str = "arguments") -> None:
    """Refuse a call that carries a bank detail: an argument or field named like one, or a text shaped like
    an IBAN. Payment data is a human process; the profile neither takes nor returns it. The value of a
    top-level opaque argument (`OPAQUE_ARGUMENTS`) is not read for an IBAN shape."""
    if isinstance(value, dict):
        for key, item in value.items():
            if _BANK_NAME.search(str(key)):
                raise Refused(f"{where}: `{key}` is a bank detail; the profile never takes or returns payment data")
            if where == "arguments" and key in OPAQUE_ARGUMENTS:
                continue
            refuse_bank_details(item, f"{where}.{key}")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            refuse_bank_details(item, f"{where}[{index}]")
    elif isinstance(value, str) and _IBAN_SHAPE.search(value):
        raise Refused(f"{where}: the text holds an IBAN-shaped value; the profile never takes or returns payment data")


# What the HR profile (`hr-admin/hr-admin@1`) never carries, by the NAME of a field: a base salary, a gross or net
# amount, a contract's pay. An engine's mapping must not produce one; this is the second lock on its output.
_PAY_NAME = re.compile(r"salary|wage|gross|brut|net_?pay|remuneration|payslip|daily_?cost|charge_?factor|hourly", re.I)
REDACTED = "[redacted]"


def _long_enough(found: re.Match[str]) -> bool:
    """An IBAN has 15 to 34 letters and digits: a French VAT number (13) or a 14-character reference is not one."""
    return 15 <= len(found.group().replace(" ", "")) <= 34


_IBAN_GROUPS = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,3})?(?![A-Za-z0-9])"
)


def redact(text: str) -> str:
    """The text with every IBAN-shaped run replaced: a pay label is typed by a person, who may type one."""
    return _IBAN_GROUPS.sub(lambda found: REDACTED if _long_enough(found) else found.group(), text)


def clean_output(value: Any, where: str = "answer") -> Any:
    """What an HR read may return: a copy without a bank-named key and without an IBAN-shaped text.

    A field named like a salary, a gross or net amount or a contract's pay is not dropped but REFUSED, as a
    `backend_error`: a mapping that produced one is a defect, and silently dropping it would hide it."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _PAY_NAME.search(str(key)):
                raise BackendError(f"{where}: a mapping produced `{key}`; the HR profile never carries pay")
            if _BANK_NAME.search(str(key)):
                continue
            out[key] = clean_output(item, f"{where}.{key}")
        return out
    if isinstance(value, list):
        return [clean_output(item, where) for item in value]
    if isinstance(value, str):
        return redact(value)
    return value


def overlaps(first: str, last: str, start: date | None, end: date | None) -> bool:
    """Whether an absence from `first` to `last` (YYYY-MM-DD, `last` empty for one day) overlaps `start`..`end`."""
    last = last or first
    return (start is None or last >= start.isoformat()) and (end is None or first <= end.isoformat())


def encode_cursor(offset: int) -> str:
    """An opaque page cursor: callers hand it back as it came and never read it."""
    return base64.urlsafe_b64encode(f"o{offset}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        if raw[0] == "o" and raw[1:].isdigit():
            return int(raw[1:])
    except (binascii.Error, UnicodeDecodeError, IndexError):
        pass
    raise Refused("bad_cursor: not a cursor this server gave; pass next_cursor back as it came")


def parse_date(value: str, name: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise Refused(f"{name} must be a date YYYY-MM-DD, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise Refused(f"{name} must be a date YYYY-MM-DD, got {value!r}") from error


MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


def parse_month(value: str, name: str) -> str:
    if not isinstance(value, str) or not MONTH.match(value):
        raise Refused(f"{name} must be a month YYYY-MM, got {value!r}")
    return value


def parse_amount(value: str, name: str, *, positive: bool) -> Decimal:
    """A decimal-point amount written as text; never a float (the arithmetic is the server's, exact)."""
    if not isinstance(value, str):
        raise Refused(f"{name} must be a decimal number written as text with a point, got {value!r}")
    if not re.fullmatch(r"\d{1,15}(\.\d{1,6})?", value.strip()):
        raise Refused(f"{name} must be a decimal number written with a point (digits only), got {value!r}")
    try:
        amount = Decimal(value.strip())
    except InvalidOperation as error:
        raise Refused(f"{name} must be a decimal number written with a point, got {value!r}") from error
    if not amount.is_finite() or amount < 0 or (positive and amount == 0):
        raise Refused(f"{name} must be {'greater than' if positive else 'at least'} zero")
    return amount


def money(amount: Decimal) -> str:
    return f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}"


def number(amount: Decimal) -> str:
    """A quantity or a number of days: as many decimals as it needs, none when whole."""
    text = f"{amount.normalize():f}"
    return text


@dataclass(frozen=True)
class Page:
    """One page of a listing; `next_cursor` is `None` on the last."""

    items: list[dict[str, Any]]
    total: int
    limit: int
    offset: int

    @property
    def next_cursor(self) -> str | None:
        end = self.offset + len(self.items)
        return encode_cursor(end) if end < self.total else None


def paginate(rows: list[dict[str, Any]], limit: int, offset: int) -> Page:
    """A page of an already filtered and ordered list."""
    return Page(items=rows[offset : offset + limit], total=len(rows), limit=limit, offset=offset)
