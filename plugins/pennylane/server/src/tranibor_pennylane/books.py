# SPDX-License-Identifier: Apache-2.0
"""The nine tools of `accounting/accounting@1`, mapped onto Pennylane's API v2, and two more of this provider's own:
the card payments of Pennylane's business account (`list_card_expenses`) and their receipt (`get_card_expense_receipt`),
what a person's automation reads to record them as expense lines (core ADR 0334).

How a tool answers is one rule, repeated: read the whole list Pennylane holds for the question (one date range pushed
down, the cursor replayed), keep what the profile's filters keep, sort as the profile says, then cut the page.
Pennylane gives no total and its order is by id; the profile wants both, so the full list is the price. A snapshot is
kept for `SNAPSHOT_TTL` seconds so paging through an answer does not read it again, and the cursor this server hands
back is a position in that answer, bound to the question (a cursor handed to another question is `bad_cursor`).

What Pennylane does not say is not invented: see PROFILE.md and the procedure's "What is mapped, and what is not".
Pennylane's `iban` and `billing_iban` are dropped by the client as they are read, and `scrub` is the last lock.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import re
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import Pennylane
from .errors import Failure, refused
from .guard import refuse_bank_details, scrub

SNAPSHOT_TTL = 30.0
NAMES_TTL = 300.0
DEFAULT_LIMIT = 100
ALLOCATION_CONCURRENCY = 4
#: The most cards one `list_card_expenses` names.
MAX_CARDS = 20
#: How long Pennylane's `public_file_url` stays valid (measured on API v2: about 30 minutes).
RECEIPT_URL_MINUTES = 30

PAYMENT_STATUSES = ("unpaid", "partially_paid", "paid")
CUSTOMER_STATES = ("draft", "issued", "cancelled")
SUPPLIER_STATES = ("draft", "validated", "cancelled")
DIRECTIONS = ("credit", "debit")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_TEXT = 200
CENTS = Decimal("0.01")
ZERO = Decimal(0)

#: Pennylane's supplier-invoice `accounting_status` to the profile's `state`. Anything else is a `backend_error`
#: (an API that changed under us is said, not guessed at).
SUPPLIER_STATE = {
    "draft": "draft",
    "archived": "cancelled",
    "entry": "validated",
    "validation_needed": "validated",
    "complete": "validated",
}

Row = dict[str, Any]


def _unexpected(what: str) -> Failure:
    return Failure("backend_error", f"Pennylane answered something API v2 does not document: {what}")


def dec(value: Any, what: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise _unexpected(f"`{what}` is not a number") from None


def money(value: Decimal) -> str:
    return format(value.quantize(CENTS), "f")


def _amount(row: Row, key: str) -> Decimal | None:
    value = row.get(key)
    return None if value is None else dec(value, key)


def _ref_id(ref: Any) -> str | None:
    if isinstance(ref, dict) and ref.get("id") is not None:
        return str(ref["id"])
    return None


def payment_status(total: Decimal, remaining: Decimal) -> str:
    """paid when nothing remains, unpaid when everything does, else partially paid (credit notes: same, negative)."""
    if remaining == ZERO:
        return "paid"
    if remaining == total:
        return "unpaid"
    return "partially_paid"


# ───────────────────────────── arguments ─────────────────────────────


def _text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise refused(f"`{name}` is a non-empty text of at most {MAX_TEXT} characters")
    return value.strip()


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


def _id(name: str, value: Any) -> str:
    return _text(name, value)


def _only(args: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    """The arguments that carry a value, once they are known and free of bank details."""
    refuse_bank_details(args)
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise refused(f"unknown argument(s): {', '.join(unknown)}")
    return {k: v for k, v in args.items() if v is not None}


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


# ───────────────────────────── the service ─────────────────────────────


class Books:
    def __init__(
        self,
        pennylane: Pennylane,
        *,
        instance: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pl = pennylane
        self.instance = instance
        self._clock = clock
        self._snapshots: dict[str, tuple[float, list[Row]]] = {}

    # ── reading with a snapshot ──

    async def _rows(self, path: str, filters: list[dict[str, str]]) -> list[Row]:
        key = f"{path}|{json.dumps(filters, sort_keys=True)}"
        now = self._clock()
        held = self._snapshots.get(key)
        if held is not None and held[0] > now:
            return held[1]
        rows = await self.pl.scan(path, filters)
        self._snapshots = {k: v for k, v in self._snapshots.items() if v[0] > now}
        self._snapshots[key] = (now + SNAPSHOT_TTL, rows)
        return rows

    async def _names(self, kind: str) -> dict[str, str]:
        key = f"names:{kind}"
        now = self._clock()
        held = self._snapshots.get(key)
        if held is not None and held[0] > now:
            return {r["id"]: r["name"] for r in held[1]}
        rows = await self.pl.scan(f"/{kind}")
        names = [{"id": str(r["id"]), "name": _party_name(r)} for r in rows if r.get("id") is not None]
        self._snapshots[key] = (now + NAMES_TTL, names)
        return {r["id"]: r["name"] for r in names}

    async def _party(self, kind: str, ref: Any, names: dict[str, str] | None) -> dict[str, str] | None:
        ident = _ref_id(ref)
        if ident is None:
            return None
        if names is not None and ident in names:
            return {"id": ident, "name": names[ident]}
        try:
            row = await self.pl.get(f"/{kind}/{ident}")
        except Failure as failure:
            if failure.code != "not_found":
                raise
            return {"id": ident, "name": "(unknown)"}
        return {"id": ident, "name": _party_name(row)}

    def _page(self, tool: str, args: dict[str, Any], rows: list[Row], limit: int) -> tuple[list[Row], int, str | None]:
        key = _key(tool, args)
        offset = _decode(args["cursor"], key) if args.get("cursor") else 0
        if offset > len(rows):
            raise refused("bad_cursor: the answer is shorter than this cursor's position; ask again from the start")
        end = offset + limit
        return rows[offset:end], len(rows), _encode(end, key) if end < len(rows) else None

    @staticmethod
    def _dates(args: dict[str, Any]) -> list[dict[str, str]]:
        """The one filter pushed down to Pennylane: the document date range (`date`, Pennylane's own example)."""
        out = []
        if "issued_from" in args:
            out.append({"field": "date", "operator": "gteq", "value": args["issued_from"]})
        if "issued_to" in args:
            out.append({"field": "date", "operator": "lteq", "value": args["issued_to"]})
        return out

    # ── get_provider ──

    async def get_provider(self, **args: Any) -> Row:
        _only(args, set())
        me = await self.pl.get("/me")
        company = me.get("company")
        name = company.get("name") if isinstance(company, dict) else None
        out: Row = {"instance": self.instance, "provider": "Pennylane"}
        if isinstance(name, str) and name:
            out["entity"] = name
        return scrub(out)  # type: ignore[no-any-return]

    # ── customer invoices ──

    async def list_customer_invoices(self, **args: Any) -> Row:
        given = _only(
            args,
            {
                "customer_id", "state", "payment_status", "issued_from", "issued_to", "due_before",
                "overdue_on", "number", "reference", "limit", "cursor",
            },
        )  # fmt: skip
        if "reference" in given:
            raise Failure(
                "not_supported",
                "Pennylane's invoice has no customer-facing reference (its `external_reference` belongs to the "
                "integration that made the invoice): filter by `number` instead",
            )
        for name in ("customer_id", "number"):
            if name in given:
                given[name] = _text(name, given[name])
        if "state" in given:
            given["state"] = _enum("state", given["state"], CUSTOMER_STATES)
        if "payment_status" in given:
            given["payment_status"] = _enum("payment_status", given["payment_status"], PAYMENT_STATUSES)
        for name in ("issued_from", "issued_to", "due_before", "overdue_on"):
            if name in given:
                given[name] = _date(name, given[name])
        limit = _limit(given.get("limit"))
        rows = await self._rows("/customer_invoices", self._dates(given))
        names = await self._names("customers")
        invoices = [self._customer_invoice(r, await self._party("customers", r.get("customer"), names)) for r in rows]
        kept = [i for i in invoices if _keeps(i, given, drafts_by_default=False, party="customer")]
        kept.sort(key=_by_date_then_id)
        page, total, nxt = self._page("list_customer_invoices", given, kept, limit)
        return scrub({"invoices": page, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def get_customer_invoice(self, **args: Any) -> Row:
        given = _only(args, {"invoice_id"})
        ident = _numeric_id(_id("invoice_id", given.get("invoice_id")))
        row = await self.pl.get(f"/customer_invoices/{ident}")
        party = await self._party("customers", row.get("customer"), None)
        invoice = self._customer_invoice(row, party)
        invoice["lines"] = [_line(r) for r in await self.pl.scan(f"/customer_invoices/{ident}/invoice_lines")]
        return scrub({"invoice": invoice})  # type: ignore[no-any-return]

    @staticmethod
    def _customer_invoice(row: Row, customer: dict[str, str] | None) -> Row:
        total = _amount(row, "currency_amount")
        if total is None or "id" not in row:
            raise _unexpected("an invoice without `id` or `currency_amount`")
        draft = bool(row.get("draft")) or row.get("status") == "draft"
        state = "draft" if draft else "cancelled" if row.get("status") in ("cancelled", "canceled") else "issued"
        remaining = _remaining(row, total)
        out: Row = {
            "id": str(row["id"]),
            "customer": customer or {"id": "", "name": "(unknown)"},
            "state": state,
            "payment_status": payment_status(total, remaining),
            "currency": str(row.get("currency") or "").upper(),
            "total_incl_tax": money(total),
            "amount_paid": money(total - remaining),
            "amount_remaining": money(remaining),
        }
        _common(row, out, number_key="invoice_number", total=total)
        return out

    # ── supplier invoices ──

    async def list_supplier_invoices(self, **args: Any) -> Row:
        given = _only(
            args,
            {
                "supplier_id", "state", "payment_status", "issued_from", "issued_to", "due_before",
                "overdue_on", "number", "limit", "cursor",
            },
        )  # fmt: skip
        for name in ("supplier_id", "number"):
            if name in given:
                given[name] = _text(name, given[name])
        if "state" in given:
            given["state"] = _enum("state", given["state"], SUPPLIER_STATES)
        if "payment_status" in given:
            given["payment_status"] = _enum("payment_status", given["payment_status"], PAYMENT_STATUSES)
        for name in ("issued_from", "issued_to", "due_before", "overdue_on"):
            if name in given:
                given[name] = _date(name, given[name])
        limit = _limit(given.get("limit"))
        rows = await self._rows("/supplier_invoices", self._dates(given))
        names = await self._names("suppliers")
        invoices = [self._supplier_invoice(r, await self._party("suppliers", r.get("supplier"), names)) for r in rows]
        kept = [i for i in invoices if _keeps(i, given, drafts_by_default=True, party="supplier")]
        kept.sort(key=_by_date_then_id)
        page, total, nxt = self._page("list_supplier_invoices", given, kept, limit)
        return scrub({"invoices": page, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def get_supplier_invoice(self, **args: Any) -> Row:
        given = _only(args, {"invoice_id"})
        ident = _numeric_id(_id("invoice_id", given.get("invoice_id")))
        row = await self.pl.get(f"/supplier_invoices/{ident}")
        party = await self._party("suppliers", row.get("supplier"), None)
        invoice = self._supplier_invoice(row, party)
        invoice["lines"] = [_line(r) for r in await self.pl.scan(f"/supplier_invoices/{ident}/invoice_lines")]
        return scrub({"invoice": invoice})  # type: ignore[no-any-return]

    @staticmethod
    def _supplier_invoice(row: Row, supplier: dict[str, str] | None) -> Row:
        total = _amount(row, "currency_amount")
        if total is None or "id" not in row:
            raise _unexpected("an invoice without `id` or `currency_amount`")
        status = row.get("accounting_status")
        if status not in SUPPLIER_STATE:
            raise _unexpected(f"accounting_status `{status}`")
        remaining = _remaining(row, total)
        out: Row = {
            "id": str(row["id"]),
            "supplier": supplier or {"id": "", "name": "(unknown)"},
            "state": SUPPLIER_STATE[str(status)],
            "payment_status": payment_status(total, remaining),
            "currency": str(row.get("currency") or "").upper(),
            "total_incl_tax": money(total),
            "amount_remaining": money(remaining),
            "has_document": bool(row.get("public_file_url") or row.get("filename")),
        }
        _common(row, out, number_key="invoice_number", total=total)
        return out

    # ── suppliers ──

    async def list_suppliers(self, **args: Any) -> Row:
        given = _only(args, {"name", "registration_number", "country", "include_archived", "limit", "cursor"})
        for name in ("name", "registration_number", "country"):
            if name in given:
                given[name] = _text(name, given[name])
        if "include_archived" in given and not isinstance(given["include_archived"], bool):
            raise refused("`include_archived` is true or false")
        limit = _limit(given.get("limit"))
        suppliers = [_supplier(r) for r in await self._rows("/suppliers", [])]
        needle = given.get("name", "").casefold()
        reg = _digits(given.get("registration_number", ""))
        country = given.get("country", "").upper()
        kept = [
            s
            for s in suppliers
            if (given.get("include_archived") or s["status"] == "active")
            and needle in s["name"].casefold()
            and (not reg or _digits(s.get("registration_number", "")) == reg)
            and (not country or s.get("country", "").upper() == country)
        ]
        kept.sort(key=lambda s: (s["name"].casefold(), _id_key(s["id"])))
        page, total, nxt = self._page("list_suppliers", given, kept, limit)
        return scrub({"suppliers": page, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def get_supplier(self, **args: Any) -> Row:
        given = _only(args, {"supplier_id"})
        ident = _numeric_id(_id("supplier_id", given.get("supplier_id")))
        return scrub({"supplier": _supplier(await self.pl.get(f"/suppliers/{ident}"))})  # type: ignore[no-any-return]

    # ── bank movements ──

    async def list_unreconciled_transactions(self, **args: Any) -> Row:
        given = _only(args, {"from", "to", "direction", "min_amount", "limit", "cursor"})
        for name in ("from", "to"):
            if name in given:
                given[name] = _date(name, given[name])
        if "direction" in given:
            given["direction"] = _enum("direction", given["direction"], DIRECTIONS)
        floor = _min_amount(given["min_amount"]) if "min_amount" in given else None
        limit = _limit(given.get("limit"))
        rows = await self._rows("/transactions", _range(given))
        movements = [_transaction(r) for r in rows if not _reconciled(r)]
        kept = [
            m
            for m in movements
            if (given.get("direction") in (None, m["direction"]))
            and (floor is None or abs(Decimal(m["amount"])) >= floor)
        ]
        kept.sort(key=lambda m: (m["date"], _id_key(m["id"])), reverse=True)
        page, total, nxt = self._page("list_unreconciled_transactions", given, kept, limit)
        await self._counterparties(page, rows)
        return scrub({"transactions": page, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def _counterparties(self, page: list[Row], rows: list[Row]) -> None:
        """The counterparty's name, for the rows of the page only (a customer or a supplier Pennylane matched)."""
        by_id = {str(r["id"]): r for r in rows}
        customers: dict[str, str] | None = None
        suppliers: dict[str, str] | None = None
        for movement in page:
            raw = by_id[movement["id"]]
            if _ref_id(raw.get("customer")) is not None:
                customers = customers if customers is not None else await self._names("customers")
                party = await self._party("customers", raw.get("customer"), customers)
            elif _ref_id(raw.get("supplier")) is not None:
                suppliers = suppliers if suppliers is not None else await self._names("suppliers")
                party = await self._party("suppliers", raw.get("supplier"), suppliers)
            else:
                continue
            if party is not None:
                movement["counterparty_name"] = party["name"]

    # ── matched invoices ──

    async def _matched(self, transaction_id: Any, side: str) -> list[Row]:
        """The invoices of one side ("supplier" or "customer") Pennylane matched to a movement, as references.

        `/transactions/{id}/matched_invoices` lists `{id, type, url}`, `type` being `supplier` or `customer`: not
        the invoices themselves (measured on a real account on 2026-12-22, where every card payment read as
        unmatched while it was matched). A row carrying its side's key is an invoice already (an older shape,
        still served by some mocks) and is kept as it is."""
        rows = await self.pl.scan(f"/transactions/{transaction_id}/matched_invoices")
        return [r for r in rows if r.get("id") is not None and (r.get("type") == side or side in r)]

    async def _invoice(self, side: str, reference: Row) -> Row | None:
        """The invoice a reference of `_matched` names, read at its own path; `None` when it is gone."""
        if side in reference:
            return reference
        try:
            return await self.pl.get(f"/{side}_invoices/{_numeric_id(str(reference['id']))}")
        except Failure as failure:
            if failure.code == "not_found":
                return None
            raise

    # ── receipts ──

    async def list_receipts(self, **args: Any) -> Row:
        given = _only(args, {"from", "to", "customer_id", "customer_invoice_id", "reconciled", "limit", "cursor"})
        for name in ("from", "to"):
            if name in given:
                given[name] = _date(name, given[name])
        for name in ("customer_id", "customer_invoice_id"):
            if name in given:
                given[name] = _text(name, given[name])
        if "reconciled" in given and not isinstance(given["reconciled"], bool):
            raise refused("`reconciled` is true or false")
        limit = _limit(given.get("limit"))
        only: set[str] | None = None
        if "customer_invoice_id" in given:
            ident = given["customer_invoice_id"]
            if not ident.isdigit():
                raise refused("`customer_invoice_id` names no invoice of Pennylane")
            try:
                only = {str(t["id"]) for t in await self.pl.scan(f"/customer_invoices/{ident}/matched_transactions")}
            except Failure as failure:
                if failure.code != "not_found":
                    raise
                raise refused("`customer_invoice_id` names no invoice of Pennylane") from None
        rows = await self._rows("/transactions", _range(given))
        kept_rows = [
            r
            for r in rows
            if _is_credit(r)
            and (only is None or str(r["id"]) in only)
            and ("customer_id" not in given or _ref_id(r.get("customer")) == given["customer_id"])
            and ("reconciled" not in given or _reconciled(r) == given["reconciled"])
        ]
        kept_rows.sort(key=lambda r: (str(r.get("date")), _id_key(str(r["id"]))), reverse=True)
        page_rows, total, nxt = self._page("list_receipts", given, kept_rows, limit)
        customers = await self._names("customers") if any(r.get("customer") for r in page_rows) else {}
        gate = asyncio.Semaphore(ALLOCATION_CONCURRENCY)

        async def receipt(row: Row) -> Row:
            out = _receipt(row)
            party = await self._party("customers", row.get("customer"), customers)
            if party is not None:
                out["customer"] = party
            if out["reconciled"]:
                async with gate:
                    allocations = await self._allocations(row)
                if allocations is not None:
                    out["allocations"] = allocations
            else:
                out["allocations"] = []
            return out

        receipts = list(await asyncio.gather(*(receipt(r) for r in page_rows)))
        return scrub({"receipts": receipts, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def _allocations(self, transaction: Row) -> list[Row] | None:
        """The customer invoices a movement settles. Pennylane lists them without the amount each took: with one
        invoice the amount is the smaller of the movement and the invoice, with several the split is not served
        (`None`: the receipt says it is reconciled and lists no allocation)."""
        references = await self._matched(transaction["id"], "customer")
        if len(references) != 1:
            return [] if not references else None
        invoice = await self._invoice("customer", references[0])
        if invoice is None:
            return None
        invoice_total = _amount(invoice, "currency_amount")
        movement = _amount(transaction, "currency_amount")
        if invoice_total is None or movement is None:
            return None
        return [{"customer_invoice_id": str(invoice["id"]), "amount": money(min(movement, invoice_total))}]

    # ── card expenses (this provider's own, not in the profile) ──

    async def list_card_expenses(self, **args: Any) -> Row:
        """The card payments of Pennylane's business account ("Compte Pro"), by date then id.

        Pennylane has no card object and no card filter: a payment made with one of its cards is a bank movement that
        carries `pro_account_expense = {employee, card_masked_number}`, and only the date and the bank account are
        filtered on Pennylane's side (`account_id`, Pennylane's id of the account; the movement's own `bank_account`
        reference is dropped on arrival with every bank-named key, so it is not returned). So the movements of the
        range are read whole, the card ones kept here (by the
        last four digits of the card, by the employee), and only the page's rows cost one more call each, for the
        supplier invoice Pennylane matched (its VAT; a movement has none). A card of another bank is a plain movement,
        and a payment still pending at the card is not in Pennylane at all."""
        given = _only(args, {"cards", "employee_id", "from", "to", "account_id", "limit", "cursor"})
        if "cards" in given:
            cards = given["cards"]
            if not isinstance(cards, list) or not cards or len(cards) > MAX_CARDS:
                raise refused(f"`cards` is a list of 1 to {MAX_CARDS} card numbers, masked as Pennylane shows them")
            given["cards"] = sorted({_last_four(card) for card in cards})
        for name in ("employee_id", "account_id"):
            if name in given:
                given[name] = _text(name, given[name])
        if "account_id" in given and not given["account_id"].isdigit():
            raise refused("`account_id` names no bank account of Pennylane (its ids are numbers)")
        for name in ("from", "to"):
            if name in given:
                given[name] = _date(name, given[name])
        if "from" in given and "to" in given and given["from"] > given["to"]:
            raise refused("`from` is after `to`")
        limit = _limit(given.get("limit"))
        filters = _range(given)
        if "account_id" in given:
            # Pennylane's own filter field; the argument is `account_id` because the guard refuses any name that
            # starts with `bank`: it is the id Pennylane gives the account, never its number.
            filters.append({"field": "bank_account_id", "operator": "eq", "value": given["account_id"]})
        rows = await self._rows("/transactions", filters)
        kept = [
            r
            for r in rows
            if _is_card_expense(r)
            and ("cards" not in given or _card_digits(r) in given["cards"])
            and ("employee_id" not in given or _employee_id(r) == given["employee_id"])
        ]
        kept.sort(key=lambda r: (str(r.get("date")), _id_key(str(r["id"]))))
        page_rows, total, nxt = self._page("list_card_expenses", given, kept, limit)
        gate = asyncio.Semaphore(ALLOCATION_CONCURRENCY)
        # The supplier's name, from the list of suppliers held an hour, read only when a row of the page names one.
        names = await self._names("suppliers") if any(_ref_id(r.get("supplier")) for r in page_rows) else None

        async def expense(row: Row) -> Row:
            out = _card_expense(row)
            supplier = await self._party("suppliers", row.get("supplier"), names)
            if supplier is not None:
                out["supplier"] = supplier
            async with gate:
                references = await self._matched(row["id"], "supplier")
                invoices = [i for i in [await self._invoice("supplier", r) for r in references] if i is not None]
            _add_invoice(out, invoices)
            return out

        expenses = list(await asyncio.gather(*(expense(r) for r in page_rows)))
        return scrub({"expenses": expenses, "total": total, "next_cursor": nxt})  # type: ignore[no-any-return]

    async def get_card_expense_receipt(self, **args: Any) -> Row:
        """The documents of the supplier invoices Pennylane matched to one card payment: their file's URL, which
        Pennylane signs for about 30 minutes. Fetch it at once; never store it."""
        given = _only(args, {"expense_id"})
        ident = _numeric_id(_id("expense_id", given.get("expense_id")))
        row = await self.pl.get(f"/transactions/{ident}")
        if not _is_card_expense(row):
            raise Failure(
                "not_found", f"the bank movement {ident} is not a card payment of Pennylane's business account"
            )
        documents: list[Row] = []
        for reference in await self._matched(ident, "supplier"):
            invoice = await self._invoice("supplier", reference)
            if invoice is None or invoice.get("id") is None:
                continue
            document: Row = scrub({"invoice_id": str(invoice["id"])})
            for source, target in (("invoice_number", "number"), ("filename", "filename")):
                if isinstance(invoice.get(source), str) and invoice[source]:
                    document[target] = scrub(invoice[source])
            url = invoice.get("public_file_url")
            # The URL is a signed link: it is passed as it came, never through `redact`, which could cut a signature.
            if isinstance(url, str) and url.startswith("https://"):
                document["url"] = url
            documents.append(document)
        return {"expense_id": ident, "documents": documents, "url_valid_minutes": RECEIPT_URL_MINUTES}


# ───────────────────────────── mapping ─────────────────────────────


def _numeric_id(value: str) -> str:
    if not value.isdigit():
        raise Failure("not_found", "Pennylane has no such object")
    return value


def _id_key(value: str) -> tuple[int, int, str]:
    return (0, int(value), "") if value.isdigit() else (1, 0, value)


def _by_date_then_id(item: Row) -> tuple[int, str, tuple[int, int, str]]:
    issued = item.get("issue_date")
    return (0 if issued else 1, issued or "", _id_key(item["id"]))


def _digits(value: str) -> str:
    return re.sub(r"[\s.\-]", "", value)


def _party_name(row: Row) -> str:
    name = row.get("name")
    if isinstance(name, str) and name:
        return name
    return " ".join(p for p in (row.get("first_name"), row.get("last_name")) if isinstance(p, str) and p)


def _remaining(row: Row, total: Decimal) -> Decimal:
    value = _amount(row, "remaining_amount_with_tax")
    if value is not None:
        return value
    return ZERO if row.get("paid") or row.get("payment_status") == "fully_paid" else total


def _common(row: Row, out: Row, *, number_key: str, total: Decimal) -> None:
    """The fields both kinds of invoice share, added to `out` when Pennylane has them."""
    number = row.get(number_key)
    if isinstance(number, str) and number:
        out["number"] = number
    if isinstance(row.get("date"), str) and row["date"]:
        out["issue_date"] = row["date"]
    if isinstance(row.get("deadline"), str) and row["deadline"]:
        out["due_date"] = row["deadline"]
    for source, target in (("currency_amount_before_tax", "total_excl_tax"), ("currency_tax", "tax_amount")):
        value = _amount(row, source)
        if value is not None:
            out[target] = money(value)


def _keeps(invoice: Row, given: dict[str, Any], *, drafts_by_default: bool, party: str) -> bool:
    """The profile's filters, applied here: Pennylane is asked for the date range only."""
    state = given.get("state")
    if state is None and not drafts_by_default and invoice["state"] == "draft":
        return False  # drafts are listed only when `state` asks for them
    if state is not None and invoice["state"] != state:
        return False
    if "payment_status" in given and invoice["payment_status"] != given["payment_status"]:
        return False
    if "customer_id" in given and invoice["customer"]["id"] != given["customer_id"]:
        return False
    if "supplier_id" in given and invoice["supplier"]["id"] != given["supplier_id"]:
        return False
    if "number" in given and invoice.get("number") != given["number"]:
        return False
    due = invoice.get("due_date")
    if "due_before" in given and not (due and due < given["due_before"]):
        return False
    if "overdue_on" in given:
        unpaid = invoice["payment_status"] != "paid" and invoice["state"] in ("issued", "validated")
        if not (unpaid and due and due < given["overdue_on"]):
            return False
    return True


def _line(row: Row) -> Row:
    amount = _amount(row, "currency_amount_before_tax")
    if amount is None:
        total, tax = _amount(row, "currency_amount"), _amount(row, "currency_tax")
        if total is None or tax is None:
            raise _unexpected("an invoice line without an amount")
        amount = total - tax
    label = row.get("label") if isinstance(row.get("label"), str) and row.get("label") else row.get("description")
    out: Row = {"description": label if isinstance(label, str) else "", "amount": money(amount)}
    quantity, unit = _amount(row, "quantity"), _amount(row, "raw_currency_unit_price")
    if quantity is not None:
        out["quantity"] = format(quantity.normalize(), "f")
    if unit is not None:
        out["unit_price"] = money(unit)
    tax = _amount(row, "currency_tax")
    if (
        tax is not None and amount != ZERO
    ):  # computed from the amounts: Pennylane's `vat_rate` is a code, not a percentage
        out["tax_rate"] = format((tax / amount * 100).quantize(CENTS).normalize(), "f")
    return out


def _supplier(row: Row) -> Row:
    if "id" not in row or not isinstance(row.get("name"), str):
        raise _unexpected("a supplier without `id` or `name`")
    out: Row = {"id": str(row["id"]), "name": row["name"], "status": "archived" if row.get("archived_at") else "active"}
    for source, target in (("reg_no", "registration_number"), ("vat_number", "vat_number")):
        if isinstance(row.get(source), str) and row[source]:
            out[target] = row[source]
    emails = row.get("emails")
    if isinstance(emails, list) and emails and isinstance(emails[0], str):
        out["email"] = emails[0]
    address = row.get("postal_address")
    if isinstance(address, dict):
        for source, target in (
            ("address", "address_line"),
            ("city", "city"),
            ("postal_code", "postal_code"),
            ("country_alpha2", "country"),
        ):  # fmt: skip
            if isinstance(address.get(source), str) and address[source]:
                out[target] = address[source]
    return out


def _min_amount(value: Any) -> Decimal:
    if not isinstance(value, str) or not re.match(r"^-?[0-9]+(\.[0-9]+)?$", value):
        raise refused("`min_amount` is a decimal number written as text, with a point")
    return abs(Decimal(value))


def _range(given: dict[str, Any]) -> list[dict[str, str]]:
    out = []
    if "from" in given:
        out.append({"field": "date", "operator": "gteq", "value": given["from"]})
    if "to" in given:
        out.append({"field": "date", "operator": "lteq", "value": given["to"]})
    return out


def _reconciled(row: Row) -> bool:
    """Nothing left to match: Pennylane's `outstanding_balance` is empty or zero."""
    balance = _amount(row, "outstanding_balance")
    return balance is None or balance == ZERO


def _is_credit(row: Row) -> bool:
    amount = _amount(row, "currency_amount")
    return amount is not None and amount > ZERO


def _transaction(row: Row) -> Row:
    amount = _amount(row, "currency_amount")
    if amount is None or "id" not in row or not isinstance(row.get("date"), str):
        raise _unexpected("a bank transaction without `id`, `date` or `currency_amount`")
    return {
        "id": str(row["id"]),
        "date": row["date"],
        "amount": money(amount),
        "currency": str(row.get("currency") or "").upper(),
        "direction": "credit" if amount >= ZERO else "debit",
        "label": row.get("label") if isinstance(row.get("label"), str) else "",
    }


def _receipt(row: Row) -> Row:
    movement = _transaction(row)
    return {
        "id": movement["id"],
        "date": movement["date"],
        "amount": movement["amount"],
        "currency": movement["currency"],
        "label": movement["label"],
        "reconciled": _reconciled(row),
    }


# ── card expenses ──


def _last_four(card: Any) -> str:
    """The last four digits of a card number as a person writes it or as Pennylane masks it."""
    digits = re.sub(r"\D", "", card) if isinstance(card, str) and len(card) <= 40 else ""
    if len(digits) < 4:
        raise refused("each of `cards` holds at least the last four digits of the card, e.g. `**** 4242` or `4242`")
    return digits[-4:]


def _pro(row: Row) -> Row | None:
    pro = row.get("pro_account_expense")
    return pro if isinstance(pro, dict) else None


def _is_card_expense(row: Row) -> bool:
    pro = _pro(row)
    return pro is not None and isinstance(pro.get("card_masked_number"), str) and bool(pro["card_masked_number"])


def _card_digits(row: Row) -> str | None:
    pro = _pro(row) or {}
    digits = re.sub(r"\D", "", str(pro.get("card_masked_number") or ""))
    return digits[-4:] if len(digits) >= 4 else None


def _employee_id(row: Row) -> str | None:
    employee = (_pro(row) or {}).get("employee")
    return str(employee["id"]) if isinstance(employee, dict) and employee.get("id") is not None else None


def _card_expense(row: Row) -> Row:
    movement = _transaction(row)
    pro = _pro(row) or {}
    out: Row = {
        "id": movement["id"],
        "date": movement["date"],
        "amount": money(abs(Decimal(movement["amount"]))),
        "currency": movement["currency"],
        "direction": movement["direction"],
        "label": movement["label"],
        "card": str(pro.get("card_masked_number") or ""),
        "categories": _category_labels(row),
    }
    employee = pro.get("employee")
    if isinstance(employee, dict) and employee.get("id") is not None:
        out["employee"] = {"id": str(employee["id"]), "name": _party_name({**employee, "name": None})}
    return out


def _category_labels(row: Row) -> list[str]:
    """The labels of the categories Pennylane carries on the movement itself (`categories`, each `{id, label, weight,
    category_group}`), in its order, each once; empty when the movement has none, as about half have."""
    labels: list[str] = []
    for category in row.get("categories") or []:
        label = category.get("label") if isinstance(category, dict) else None
        if isinstance(label, str) and label.strip() and label.strip() not in labels:
            labels.append(label.strip())
    return labels


def _add_invoice(expense: Row, supplier_invoices: list[Row]) -> None:
    """The supplier invoice Pennylane matched to the payment, when it is ONE: its total, its VAT, whether a file is
    attached. Its VAT is the payment's (`vat_amount`) only when the invoice's total is the payment's amount; with
    several invoices the split is Pennylane's and is not served."""
    expense["matched_supplier_invoices"] = len(supplier_invoices)
    expense["receipt"] = any(bool(i.get("public_file_url") or i.get("filename")) for i in supplier_invoices)
    if len(supplier_invoices) != 1:
        return
    row = supplier_invoices[0]
    total = _amount(row, "currency_amount")
    if total is None or row.get("id") is None:
        return
    invoice: Row = {
        "id": str(row["id"]),
        "total_incl_tax": money(total),
        "has_document": bool(row.get("public_file_url") or row.get("filename")),
    }
    if isinstance(row.get("invoice_number"), str) and row["invoice_number"]:
        invoice["number"] = row["invoice_number"]
    tax = _amount(row, "currency_tax")
    if tax is not None:
        invoice["vat_amount"] = money(tax)
        if abs(total) == Decimal(expense["amount"]):
            expense["vat_amount"] = money(abs(tax))
    expense["invoice"] = invoice
