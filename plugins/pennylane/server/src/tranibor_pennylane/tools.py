# SPDX-License-Identifier: Apache-2.0
"""The nine tools of `accounting/accounting@1` over Pennylane's Company API v2. All reads.

Mapping (the procedure's table says the same):

- a company token belongs to one company: `get_provider` lists that one, from `GET /me`;
- customer invoices: `GET /customer_invoices` (and `/{id}/invoice_lines`, `/{id}/payments`); a credit note is
  `status: credit_note` or has a `credited_invoice`, its amounts returned positive;
- payments received: incoming bank transactions (`GET /transactions`, `amount` > 0) of a customer, each with the
  customer invoices it is matched to (`/transactions/{id}/matched_invoices`);
- unreconciled transactions: those whose `outstanding_balance` is set and not zero (`null` means nothing to
  reconcile, `"0.0"` everything reconciled);
- supplier invoices: `GET /supplier_invoices`, their state read from `payment_status` then `accounting_status`;
- suppliers: `GET /suppliers`, never their `iban`.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import PennylaneClient, condition
from .config import Settings
from .errors import NotFound, Refused
from .rules import money, page

PROVIDER = "pennylane"
DEFAULT_CURRENCY = "EUR"
CANCELLED_CUSTOMER = frozenset({"cancelled", "partially_cancelled", "archived"})
PAID_SUPPLIER = frozenset({"fully_paid", "paid_offline", "payment_found"})
UNREVIEWED_ACCOUNTING = frozenset({"draft", "validation_needed"})
CUSTOMER_STATUSES = frozenset({"draft", "issued", "partially_paid", "paid", "cancelled"})
SUPPLIER_STATUSES = frozenset({"received", "approved", "partially_paid", "paid", "cancelled"})
_REGISTRATION_NOISE = re.compile(r"[\s.\-]")


def _ident(value: str, name: str) -> str:
    text = str(value).strip()
    if not text.isdigit() or len(text) > 18:
        raise Refused(f"`{name}` is a Pennylane id (digits)")
    return text


def _day(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise Refused(f"`{name}` is a date, YYYY-MM-DD") from error


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value)) if value not in (None, "") else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _positive(value: Any) -> str:
    return money(abs(_decimal(value)))


def _ref(row: dict[str, Any], name: str) -> str | None:
    ref = row.get(name)
    return str(ref["id"]) if isinstance(ref, dict) and ref.get("id") is not None else None


def _contains(text: str | None, needle: str | None) -> bool:
    return needle is None or needle.casefold() in (text or "").casefold()


def _by_due_date(row: dict[str, Any]) -> tuple[bool, str, int]:
    return (row["due_date"] is None, row["due_date"] or "", int(row["id"]))


def _latest_first(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["date"], int(r["id"])), reverse=True)


def _limit_check(limit: int | None) -> None:
    if limit is not None and not 1 <= limit <= 100:
        raise Refused("`limit` is between 1 and 100")


class PennylaneTools:
    def __init__(self, client: PennylaneClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        self._company: dict[str, Any] | None = None

    # ── shared reads ──────────────────────────────────────────────────────────

    async def company(self) -> dict[str, Any]:
        if self._company is None:
            raw = (await self.client.get("/me")).get("company") or {}
            if raw.get("id") is None:
                raise NotFound("GET /me names no company: the token is not a company token")
            self._company = {
                "id": str(raw["id"]),
                "name": str(raw.get("name") or f"Company {raw['id']}"),
                "country": raw.get("country_alpha2") or raw.get("country") or None,
                "currency": raw.get("currency") or DEFAULT_CURRENCY,
            }
        return self._company

    async def _other_company(self, company_id: str | None) -> bool:
        """True when the call asks for books this instance does not keep: the answer is then empty."""
        return company_id is not None and company_id != (await self.company())["id"]

    async def _names(self, path: str) -> dict[str, str]:
        return {str(r["id"]): str(r.get("name") or "") for r in await self.client.all(path)}

    @staticmethod
    async def _gather[T](calls: list[Callable[[], Awaitable[T]]]) -> list[T]:
        gate = asyncio.Semaphore(8)

        async def one(call: Callable[[], Awaitable[T]]) -> T:
            async with gate:
                return await call()

        return list(await asyncio.gather(*(one(c) for c in calls)))

    @staticmethod
    def _dates(field: str, low: str | None, high: str | None) -> list[dict[str, Any]]:
        rules = []
        if low:
            rules.append(condition(field, "gteq", low))
        if high:
            rules.append(condition(field, "lteq", high))
        return rules

    @staticmethod
    def _line(raw: dict[str, Any]) -> dict[str, Any]:
        unit = raw.get("raw_currency_unit_price")
        tax = raw.get("currency_tax", raw.get("tax"))
        return {
            "description": str(raw.get("description") or raw.get("label") or ""),
            "quantity": str(raw["quantity"]) if raw.get("quantity") not in (None, "") else None,
            "unit_price": money(unit) if unit not in (None, "") else None,
            "amount": money(raw.get("currency_amount_before_tax", raw.get("amount"))),
            "tax_amount": money(tax) if tax not in (None, "") else None,
        }

    async def _lines(self, path: str) -> list[dict[str, Any]]:
        return [self._line(r) for r in await self.client.all(path)]

    # ── get_provider ─────────────────────────────────────────────────────────

    async def get_provider(self) -> dict[str, Any]:
        return {"instance": self.settings.instance, "provider": PROVIDER, "companies": [await self.company()]}

    # ── customer invoices ────────────────────────────────────────────────────

    def _customer_invoice(self, raw: dict[str, Any], company_id: str, customers: dict[str, str]) -> dict[str, Any]:
        status_in = str(raw.get("status") or "")
        incl = _decimal(raw.get("currency_amount", raw.get("amount")))
        remaining = abs(_decimal(raw.get("remaining_amount_with_tax")))
        credit = status_in == "credit_note" or raw.get("credited_invoice") is not None or incl < 0
        if status_in == "draft" or raw.get("draft") is True:
            status = "draft"
        elif status_in in CANCELLED_CUSTOMER:
            status = "cancelled"
        elif credit:
            status = "issued"
        elif status_in == "paid" or remaining == 0:
            status = "paid"
        elif remaining < abs(incl):
            status = "partially_paid"
        else:
            status = "issued"
        customer_id = _ref(raw, "customer")
        return {
            "id": str(raw["id"]),
            "number": raw.get("invoice_number") or None,
            "company_id": company_id,
            "customer_id": customer_id,
            "customer_name": customers.get(customer_id or "", "") or (raw.get("label") or ""),
            "status": status,
            "is_credit_note": credit,
            "issue_date": raw.get("date") or None,
            "due_date": raw.get("deadline") or None,
            "currency": str(raw.get("currency") or DEFAULT_CURRENCY),
            "amount": _positive(raw.get("currency_amount_before_tax")),
            "tax_amount": _positive(raw.get("currency_tax", raw.get("tax"))),
            "amount_incl_tax": money(abs(incl)),
            "remaining_due": money(remaining),
            "external_reference": raw.get("external_reference") or None,
        }

    async def list_customer_invoices(
        self,
        company_id: str | None,
        customer_name: str | None,
        status: str | None,
        issued_from: str | None,
        issued_to: str | None,
        unpaid_only: bool,
        overdue_on: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _limit_check(limit)
        if status is not None and status not in CUSTOMER_STATUSES:
            raise Refused(f"`status` is one of {', '.join(sorted(CUSTOMER_STATUSES))}")
        low, high, overdue = (
            _day(issued_from, "issued_from"),
            _day(issued_to, "issued_to"),
            _day(overdue_on, "overdue_on"),
        )
        query = {
            "company_id": company_id,
            "customer_name": customer_name,
            "status": status,
            "issued_from": low,
            "issued_to": high,
            "unpaid_only": unpaid_only,
            "overdue_on": overdue,
        }
        rows: list[dict[str, Any]] = []
        if not await self._other_company(company_id):
            the_company = (await self.company())["id"]
            raws, customers = await asyncio.gather(
                self.client.all("/customer_invoices", self._dates("date", low, high)), self._names("/customers")
            )
            for raw in raws:
                invoice = self._customer_invoice(raw, the_company, customers)
                # A credit note is money the company owes, never money due to it, whatever its remainder says.
                owed = (
                    not invoice["is_credit_note"]
                    and invoice["status"] not in ("draft", "cancelled")
                    and _decimal(invoice["remaining_due"]) > 0
                )
                if (
                    _contains(invoice["customer_name"], customer_name)
                    and (status is None or invoice["status"] == status)
                    and (low is None or (invoice["issue_date"] or "") >= low)
                    and (high is None or (invoice["issue_date"] or "9999") <= high)
                    and (not unpaid_only or owed)
                    and (
                        overdue is None or (owed and invoice["due_date"] is not None and invoice["due_date"] < overdue)
                    )
                ):
                    rows.append(invoice)
        rows.sort(key=_by_due_date)
        chunk, following = page(rows, limit, cursor, query)
        return {"invoices": chunk, "total": len(rows), "next_cursor": following}

    async def get_customer_invoice(self, invoice_id: str) -> dict[str, Any]:
        invoice_id = _ident(invoice_id, "invoice_id")
        raw = await self.client.get(f"/customer_invoices/{invoice_id}")
        company, customers = await asyncio.gather(self.company(), self._names("/customers"))
        invoice = self._customer_invoice(raw, company["id"], customers)
        lines, payments = await asyncio.gather(
            self._lines(f"/customer_invoices/{invoice_id}/invoice_lines"),
            self.client.all(f"/customer_invoices/{invoice_id}/payments"),
        )
        invoice["lines"] = lines
        return {
            "invoice": invoice,
            "payments": [
                {
                    "id": str(p["id"]),
                    "date": str(p.get("created_at") or "")[:10],
                    "amount": _positive(p.get("currency_amount")),
                    "currency": str(p.get("currency") or invoice["currency"]),
                    "company_id": company["id"],
                    "customer_name": invoice["customer_name"],
                    "invoice_ids": [invoice["id"]],
                    "label": p.get("label") or None,
                }
                for p in payments
            ],
        }

    # ── bank transactions ────────────────────────────────────────────────────

    async def _transactions(self, low: str, high: str) -> list[dict[str, Any]]:
        if low > high:
            raise Refused("the first date is after the second")
        raws = await self.client.all("/transactions", self._dates("date", low, high))
        return [r for r in raws if low <= str(r.get("date") or "") <= high and not r.get("archived_at")]

    async def list_payments_received(
        self,
        received_from: str,
        received_to: str,
        company_id: str | None,
        customer_name: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _limit_check(limit)
        low, high = _day(received_from, "received_from"), _day(received_to, "received_to")
        assert low is not None and high is not None
        query = {"from": low, "to": high, "company_id": company_id, "customer_name": customer_name}
        rows: list[dict[str, Any]] = []
        if not await self._other_company(company_id):
            company = await self.company()
            incoming = [t for t in await self._transactions(low, high) if _decimal(t.get("amount")) > 0]
            customers = await self._names("/customers")

            def matched(tid: str) -> Callable[[], Awaitable[list[dict[str, Any]]]]:
                return lambda: self.client.all(f"/transactions/{tid}/matched_invoices")

            matches = await self._gather([matched(str(t["id"])) for t in incoming])
            for transaction, invoices in zip(incoming, matches, strict=True):
                settled = [i for i in invoices if i.get("customer") is not None]
                customer_id = _ref(transaction, "customer") or next(
                    (cid for cid in (_ref(i, "customer") for i in settled) if cid), None
                )
                if customer_id is None and not settled:
                    continue  # money in that no customer sent: not a payment received
                name = customers.get(customer_id or "") or None
                if not _contains(name, customer_name):
                    continue
                rows.append(
                    {
                        "id": str(transaction["id"]),
                        "date": str(transaction["date"]),
                        "amount": _positive(transaction.get("currency_amount", transaction.get("amount"))),
                        "currency": str(transaction.get("currency") or company["currency"]),
                        "company_id": company["id"],
                        "customer_name": name,
                        "invoice_ids": sorted((str(i["id"]) for i in settled), key=int),
                        "label": transaction.get("label") or None,
                    }
                )
        rows = _latest_first(rows)
        chunk, following = page(rows, limit, cursor, query)
        return {"payments": chunk, "total": len(rows), "next_cursor": following}

    async def list_unreconciled_transactions(
        self,
        low_text: str,
        high_text: str,
        company_id: str | None,
        direction: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _limit_check(limit)
        if direction not in (None, "in", "out"):
            raise Refused("`direction` is in or out")
        low, high = _day(low_text, "from"), _day(high_text, "to")
        assert low is not None and high is not None
        query = {"from": low, "to": high, "company_id": company_id, "direction": direction}
        rows: list[dict[str, Any]] = []
        if not await self._other_company(company_id):
            company = await self.company()
            transactions = await self._transactions(low, high)
            open_ones = [t for t in transactions if _decimal(t.get("outstanding_balance")) != 0]
            customers, suppliers = (
                await asyncio.gather(self._names("/customers"), self._names("/suppliers")) if open_ones else ({}, {})
            )
            for t in open_ones:
                amount = _decimal(t.get("currency_amount", t.get("amount")))
                way = "in" if amount > 0 else "out"
                if direction is not None and way != direction:
                    continue
                counterparty = customers.get(_ref(t, "customer") or "") or suppliers.get(_ref(t, "supplier") or "")
                rows.append(
                    {
                        "id": str(t["id"]),
                        "date": str(t["date"]),
                        "direction": way,
                        "amount": money(abs(amount)),
                        "currency": str(t.get("currency") or company["currency"]),
                        "company_id": company["id"],
                        "label": str(t.get("label") or ""),
                        "counterparty_name": counterparty or None,
                    }
                )
        rows = _latest_first(rows)
        chunk, following = page(rows, limit, cursor, query)
        return {"transactions": chunk, "total": len(rows), "next_cursor": following}

    # ── supplier invoices and suppliers ──────────────────────────────────────

    @staticmethod
    def _supplier_status(raw: dict[str, Any]) -> str:
        payment = str(raw.get("payment_status") or "")
        accounting = str(raw.get("accounting_status") or "")
        if accounting == "archived" or raw.get("archived_at"):
            return "cancelled"
        if payment in PAID_SUPPLIER or raw.get("paid") is True:
            return "paid"
        if payment == "partially_paid":
            return "partially_paid"
        if payment == "to_be_processed" or accounting in UNREVIEWED_ACCOUNTING:
            return "received"
        return "approved"

    def _supplier_invoice(self, raw: dict[str, Any], company_id: str, suppliers: dict[str, str]) -> dict[str, Any]:
        incl = _decimal(raw.get("currency_amount", raw.get("amount")))
        supplier_id = _ref(raw, "supplier")
        return {
            "id": str(raw["id"]),
            "number": raw.get("invoice_number") or None,
            "company_id": company_id,
            "supplier_id": supplier_id,
            "supplier_name": suppliers.get(supplier_id or "", ""),
            "status": self._supplier_status(raw),
            "is_credit_note": incl < 0,
            "issue_date": raw.get("date") or None,
            "due_date": raw.get("deadline") or None,
            "currency": str(raw.get("currency") or DEFAULT_CURRENCY),
            "amount": _positive(raw.get("currency_amount_before_tax")),
            "tax_amount": _positive(raw.get("currency_tax", raw.get("tax"))),
            "amount_incl_tax": money(abs(incl)),
            "remaining_due": _positive(raw.get("remaining_amount_with_tax")),
            "label": raw.get("label") or None,
            "has_document": bool(raw.get("filename") or raw.get("public_file_url")),
        }

    async def list_supplier_invoices(
        self,
        company_id: str | None,
        supplier_id: str | None,
        status: str | None,
        issued_from: str | None,
        issued_to: str | None,
        unpaid_only: bool,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _limit_check(limit)
        if status is not None and status not in SUPPLIER_STATUSES:
            raise Refused(f"`status` is one of {', '.join(sorted(SUPPLIER_STATUSES))}")
        if supplier_id is not None:
            supplier_id = _ident(supplier_id, "supplier_id")
        low, high = _day(issued_from, "issued_from"), _day(issued_to, "issued_to")
        query = {
            "company_id": company_id,
            "supplier_id": supplier_id,
            "status": status,
            "issued_from": low,
            "issued_to": high,
            "unpaid_only": unpaid_only,
        }
        rows: list[dict[str, Any]] = []
        if not await self._other_company(company_id):
            the_company = (await self.company())["id"]
            raws, suppliers = await asyncio.gather(
                self.client.all("/supplier_invoices", self._dates("date", low, high)), self._names("/suppliers")
            )
            for raw in raws:
                invoice = self._supplier_invoice(raw, the_company, suppliers)
                if (
                    (supplier_id is None or invoice["supplier_id"] == supplier_id)
                    and (status is None or invoice["status"] == status)
                    and (low is None or (invoice["issue_date"] or "") >= low)
                    and (high is None or (invoice["issue_date"] or "9999") <= high)
                    and (
                        not unpaid_only or (invoice["status"] != "cancelled" and _decimal(invoice["remaining_due"]) > 0)
                    )
                ):
                    rows.append(invoice)
        rows.sort(key=_by_due_date)
        chunk, following = page(rows, limit, cursor, query)
        return {"invoices": chunk, "total": len(rows), "next_cursor": following}

    async def get_supplier_invoice(self, invoice_id: str) -> dict[str, Any]:
        invoice_id = _ident(invoice_id, "invoice_id")
        raw = await self.client.get(f"/supplier_invoices/{invoice_id}")
        company, suppliers = await asyncio.gather(self.company(), self._names("/suppliers"))
        invoice = self._supplier_invoice(raw, company["id"], suppliers)
        invoice["lines"] = await self._lines(f"/supplier_invoices/{invoice_id}/invoice_lines")
        return {"invoice": invoice}

    @staticmethod
    def _supplier(raw: dict[str, Any]) -> dict[str, Any]:
        address = raw.get("postal_address") if isinstance(raw.get("postal_address"), dict) else {}
        emails: list[Any] = raw["emails"] if isinstance(raw.get("emails"), list) else []
        return {
            "id": str(raw["id"]),
            "name": str(raw.get("name") or ""),
            "registration_number": raw.get("reg_no") or None,
            "vat_number": raw.get("vat_number") or None,
            "country": (address or {}).get("country_alpha2") or None,
            "emails": [str(e) for e in emails if e],
            "status": "archived" if raw.get("archived_at") else "active",
        }

    async def list_suppliers(
        self,
        company_id: str | None,
        name: str | None,
        registration_number: str | None,
        include_archived: bool,
        limit: int | None,
        cursor: str | None,
    ) -> dict[str, Any]:
        _limit_check(limit)
        wanted = _REGISTRATION_NOISE.sub("", registration_number) if registration_number is not None else None
        query = {
            "company_id": company_id,
            "name": name,
            "registration_number": wanted,
            "include_archived": include_archived,
        }
        rows: list[dict[str, Any]] = []
        if not await self._other_company(company_id):
            for raw in await self.client.all("/suppliers"):
                supplier = self._supplier(raw)
                number = _REGISTRATION_NOISE.sub("", supplier["registration_number"] or "")
                if (
                    _contains(supplier["name"], name)
                    and (wanted is None or number == wanted)
                    and (include_archived or supplier["status"] == "active")
                ):
                    rows.append(supplier)
        rows.sort(key=lambda s: (s["name"].casefold(), int(s["id"])))
        chunk, following = page(rows, limit, cursor, query)
        return {"suppliers": chunk, "total": len(rows), "next_cursor": following}

    async def get_supplier(self, supplier_id: str) -> dict[str, Any]:
        supplier_id = _ident(supplier_id, "supplier_id")
        return {"supplier": self._supplier(await self.client.get(f"/suppliers/{supplier_id}"))}
