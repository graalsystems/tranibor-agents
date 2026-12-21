# SPDX-License-Identifier: Apache-2.0
"""`purchases/purchases@1`: the records an engine hands over, the profile's shapes, and the month's recap.

Pure functions and plain data, no I/O. An engine (`engines/purchases_api.py`, `engines/purchases_fake.py`) reads and
writes BoondManager's purchases ("achats") and payments and hands over `PurchaseRecord` and `PaymentRecord`; the tools
(`purchase_tools.py`) decide which payment a month goes to and what is written; this module shapes the answers and
writes the recap (a plain-text table for the payment's comments, the same table in the PDF, `pdf.py`).

BoondManager's codes this server relies on, read on a production tenant (2026-12-21, read only):

- payment states (`setting.state.payment`): 0 forecast, 3 scheduled, 1 confirmed (transfer to make), 6 confirmed
  (transfer done), 4 upcoming withdrawal, 5 paid (invoice to retrieve), 2 paid (complete file);
- payment method (`setting.paymentMethod`) 3 is a card;
- a card's purchase is a monthly subscription (`subscription` 1): BoondManager generates one payment per month when it
  is created, each scheduled (3) at the forecast amount.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .crm import key_digest, marked_key, marker_line
from .profile import money

#: A payment scheduled, or only forecast: the ones BoondManager generated and nobody filled in yet.
STATE_FORECAST = "0"
STATE_SCHEDULED = "3"
#: "Paid, complete file" and "paid, invoice to retrieve": the states the ADV team sets on a card's month.
STATE_PAID_COMPLETE = "2"
STATE_PAID_INVOICE_TO_RETRIEVE = "5"
UNFILLED_STATES = frozenset({STATE_FORECAST, STATE_SCHEDULED})
#: The payment method of a card.
METHOD_CARD = "3"
#: The default `number` of a card's month: there is no transfer reference.
DEFAULT_NUMBER = "NA"
#: A trailing year in a title (`CB ACME AB 2026`).
_TRAILING_YEAR = re.compile(r"\s+((?:19|20)\d{2})\s*$")


@dataclass(frozen=True)
class Words:
    """The tenant's codes, each `(id, label)` in the tenant's order."""

    payment_states: list[tuple[str, str]] = field(default_factory=list)
    purchase_states: list[tuple[str, str]] = field(default_factory=list)
    purchase_types: list[tuple[str, str]] = field(default_factory=list)
    payment_methods: list[tuple[str, str]] = field(default_factory=list)

    def label(self, kind: str, code: str | None) -> dict[str, str] | None:
        if code is None or code == "":
            return None
        entries: list[tuple[str, str]] = getattr(self, kind)
        return {"id": code, "label": next((label for key, label in entries if key == code), code)}


@dataclass(frozen=True)
class PurchaseRecord:
    """A purchase as an engine read it. Every field but `id` and `title` may be unknown (`None`)."""

    id: str
    title: str
    reference: str | None = None
    type_id: str | None = None
    state_id: str | None = None
    agency_id: str | None = None
    agency_name: str | None = None
    company_id: str | None = None
    contact_id: str | None = None
    main_manager_id: str | None = None
    date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    forecast_excl_tax: str | None = None
    tax_rate: str | None = None
    subscription: str | None = None
    payment_method: str | None = None
    quantity: str | None = None

    @property
    def year(self) -> int | None:
        """The year it covers: the title's trailing year, else its start, else its date."""
        found = _TRAILING_YEAR.search(self.title)
        if found:
            return int(found.group(1))
        for day in (self.start_date, self.date):
            if day and re.match(r"^\d{4}-", day):
                return int(day[:4])
        return None


@dataclass(frozen=True)
class PaymentRecord:
    """A payment as an engine read it. `comments` is `None` when the engine did not read them (a listing row)."""

    id: str
    date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    state_id: str | None = None
    amount_excl_tax: str | None = None
    amount_incl_tax: str | None = None
    number: str | None = None
    files: int = 0
    comments: str | None = None

    @property
    def month(self) -> str | None:
        """The month it covers: its start, else its date."""
        for day in (self.start_date, self.date):
            if day and re.match(r"^\d{4}-\d{2}", day):
                return day[:7]
        return None

    @property
    def marker(self) -> str | None:
        """The digest of the action key that recorded it (`record_card_month`), or None."""
        return marked_key(self.comments)

    @property
    def filled_by_hand(self) -> bool:
        """A person filled it in: it has a number or a document, and no marker of this platform."""
        return self.marker is None and (bool((self.number or "").strip()) or self.files > 0)


@dataclass(frozen=True)
class NewPurchase:
    """What `open_card_purchase` creates, copied from a model purchase."""

    title: str
    start_date: str
    end_date: str
    quantity: str
    forecast_excl_tax: str
    comments: str
    type_id: str | None = None
    state_id: str | None = None
    agency_id: str | None = None
    company_id: str | None = None
    contact_id: str | None = None
    main_manager_id: str | None = None
    tax_rate: str | None = None
    subscription: str | None = None
    payment_method: str | None = None


@dataclass(frozen=True)
class PaymentWrite:
    """What `record_card_month` writes on a payment. The dates are sent only when the payment is created."""

    state_id: str
    amount_excl_tax: str
    amount_incl_tax: str
    number: str
    performed_date: str
    comments: str
    payment_method: str = METHOD_CARD
    tax_rates: list[str] | None = None
    date: str | None = None
    start_date: str | None = None
    end_date: str | None = None


@dataclass(frozen=True)
class CardLine:
    """One card payment of the month, validated."""

    source_id: str
    date: str
    label: str
    category: str
    amount_excl_tax: Decimal
    vat_amount: Decimal
    amount_incl_tax: Decimal
    receipt: bool
    supplier: str | None = None


# ───────────────────────────── the profile's shapes ─────────────────────────────


def amount(value: str | None) -> str:
    """An amount of the system as the profile writes it; an unknown one is zero."""
    return money(Decimal(value)) if value not in (None, "") else "0.00"


def payment(record: PaymentRecord, words: Words) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": record.id,
        "month": record.month or "",
        "state": words.label("payment_states", record.state_id) or {"id": "", "label": "unknown"},
        "amount_excl_tax": amount(record.amount_excl_tax),
        "amount_incl_tax": amount(record.amount_incl_tax),
        "number": (record.number or "").strip() or None,
        "files": max(0, int(record.files)),
        "recorded_by_tranibor": record.marker is not None,
    }
    if record.date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", record.date[:10]):
        out["date"] = record.date[:10]
    return out


def payments_by_month(records: list[PaymentRecord], words: Words) -> list[dict[str, Any]]:
    kept = [r for r in records if r.month]
    kept.sort(key=lambda r: (r.month or "", _id_key(r.id)))
    return [payment(r, words) for r in kept]


def purchase(record: PurchaseRecord, payments: list[PaymentRecord], words: Words) -> dict[str, Any]:
    out: dict[str, Any] = {"id": record.id, "title": record.title, "year": record.year or 0}
    if record.reference:
        out["reference"] = record.reference
    if record.agency_id not in (None, "", "0"):
        agency: dict[str, Any] = {"id": str(record.agency_id)}
        if record.agency_name:
            agency["name"] = record.agency_name
        out["agency"] = agency
    for key, kind, code in (
        ("type", "purchase_types", record.type_id),
        ("state", "purchase_states", record.state_id),
    ):
        coded = words.label(kind, code)
        if coded is not None:
            out[key] = coded
    if record.forecast_excl_tax not in (None, ""):
        out["forecast_excl_tax"] = amount(record.forecast_excl_tax)
    for key, value in (("start_date", record.start_date), ("end_date", record.end_date)):
        if value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value[:10]):
            out[key] = value[:10]
    out["payments"] = payments_by_month(payments, words)
    return out


def _id_key(value: str) -> tuple[int, int, str]:
    return (0, int(value), "") if value.isdigit() else (1, 0, value)


def by_title_then_id(record: PurchaseRecord) -> tuple[str, tuple[int, int, str]]:
    return (record.title.casefold(), _id_key(record.id))


# ───────────────────────────── the recap ─────────────────────────────

_COLUMNS = (("Date", 10), ("Libellé", 32), ("Fournisseur", 22), ("Catégorie", 24))
_MONEY_WIDTH = 11


def _cell(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def recap_rows(heading: str, lines: list[CardLine]) -> list[str]:
    """The month's card payments as a plain-text table: one row per line, then the totals."""
    head = " | ".join(
        [
            *(name.ljust(width) for name, width in _COLUMNS),
            *(n.rjust(_MONEY_WIDTH) for n in ("HT", "TVA", "TTC")),
            "Justificatif",
        ]
    )
    rows = [heading, "", head, "-" * len(head)]
    for line in sorted(lines, key=lambda x: (x.date, x.source_id)):
        cells = [
            _cell(line.date, 10).ljust(10),
            _cell(line.label, 32).ljust(32),
            _cell(line.supplier or "-", 22).ljust(22),
            _cell(line.category or "-", 24).ljust(24),
            money(line.amount_excl_tax).rjust(_MONEY_WIDTH),
            money(line.vat_amount).rjust(_MONEY_WIDTH),
            money(line.amount_incl_tax).rjust(_MONEY_WIDTH),
            "oui" if line.receipt else "non",
        ]
        rows.append(" | ".join(cells))
    rows.append("-" * len(head))
    missing = sum(1 for line in lines if not line.receipt)
    label = f"Total ({len(lines)} paiement{'s' if len(lines) > 1 else ''})"
    width = sum(w for _, w in _COLUMNS) + 3 * (len(_COLUMNS) - 1)
    rows.append(
        " | ".join(
            [
                label.ljust(width),
                money(sum((x.amount_excl_tax for x in lines), Decimal(0))).rjust(_MONEY_WIDTH),
                money(sum((x.vat_amount for x in lines), Decimal(0))).rjust(_MONEY_WIDTH),
                money(sum((x.amount_incl_tax for x in lines), Decimal(0))).rjust(_MONEY_WIDTH),
                "complet" if not missing else f"{missing} manquant{'s' if missing > 1 else ''}",
            ]
        )
    )
    return rows


def recap_heading(title: str, month: str) -> str:
    return f"Relevé carte {month[5:7]}/{month[:4]} - {title}"


def comments(rows: list[str], action_key: str) -> str:
    """The payment's comments: the table, then the marker of the action that wrote it."""
    return "\n".join(rows) + "\n\n" + marker_line(action_key)


def document_title(purchase_title: str, month: str, total_incl_tax: Decimal) -> str:
    """`CB ACME AB--2026.09-1234.56 Eur`: the title without its year, the month, the total including tax."""
    base = _TRAILING_YEAR.sub("", purchase_title).strip()
    return f"{base}--{month[:4]}.{month[5:7]}-{money(total_incl_tax)} Eur"


def month_bounds(month: str) -> tuple[str, str]:
    year, number = int(month[:4]), int(month[5:7])
    first = date(year, number, 1)
    following = date(year + (number == 12), number % 12 + 1, 1)
    return first.isoformat(), date.fromordinal(following.toordinal() - 1).isoformat()


__all__ = [
    "DEFAULT_NUMBER",
    "METHOD_CARD",
    "STATE_PAID_COMPLETE",
    "STATE_PAID_INVOICE_TO_RETRIEVE",
    "CardLine",
    "NewPurchase",
    "PaymentRecord",
    "PaymentWrite",
    "PurchaseRecord",
    "Words",
    "comments",
    "document_title",
    "key_digest",
    "marker_line",
    "month_bounds",
    "payment",
    "purchase",
    "recap_heading",
    "recap_rows",
]
