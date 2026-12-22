# SPDX-License-Identifier: Apache-2.0
"""A seeded Pennylane, in memory: the books of Boreal Conseil, a fictional consultancy, as API v2 serves them.

It runs where Pennylane would (an `httpx.MockTransport`), so tests, evals and the platform's demo need no account. It
reproduces the dialect, traps included, because a fake that is kinder than the API teaches a wrong client:

- `{items, has_more, next_cursor}` pages, an opaque cursor that **does not encode the filter** (a client that forgets
  to replay it gets unfiltered rows), `limit` out of 1..100 is a 400 (not clamped), default sort `-id`;
- amounts are strings; a reference is `{id, url}`, never the object; nested collections are fetched separately;
- the bank fields the real API serves (`iban` of a supplier, `billing_iban` of a customer) are present, so a server
  that copied one would show it; a bank label carries an IBAN, so a server that returned it raw would show that too;
- `401` for a bad token, `403` naming the missing scope, a plain-text `429`, and the knobs to make them happen
  (`scopes`, `fail_next`, `rate_limit_after`); `requests` records every call, `page_cap` forces many pages.

The date is fixed (2026-07-15): nothing here reads the clock.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx

TOKEN = "fake-token"  # noqa: S105 - the fake's own, accepted by nothing real
BASE = "https://app.pennylane.com/api/external/v2"
TODAY = "2026-07-15"
IBAN_IN_A_LABEL = "FR76 3000 6000 0112 3456 7890 189"

ALL_SCOPES = frozenset(
    {
        "customers:readonly", "suppliers:readonly", "customer_invoices:readonly",
        "supplier_invoices:readonly", "transactions:readonly",
    }
)  # fmt: skip
SCOPE_OF = {
    "customers": "customers:readonly",
    "suppliers": "suppliers:readonly",
    "customer_invoices": "customer_invoices:readonly",
    "supplier_invoices": "supplier_invoices:readonly",
    "transactions": "transactions:readonly",
}


def _ref(kind: str, ident: int) -> dict[str, Any]:
    return {"id": ident, "url": f"{BASE}/{kind}/{ident}"}


def _link(path: str) -> dict[str, str]:
    return {"url": f"{BASE}{path}"}


def _customer(ident: int, name: str, *, individual: bool = False) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": ident,
        "customer_type": "individual" if individual else "company",
        "billing_iban": "FR7630004000031234567890143",
        "emails": [f"billing{ident}@example.test"],
        "phone": "+33100000000",
    }
    if individual:
        row.update({"name": "", "first_name": name.split()[0], "last_name": name.split()[1]})
    else:
        row.update({"name": name, "reg_no": f"8244192{ident:02d}", "vat_number": f"FR1182441920{ident}"})
    return row


def _supplier(ident: int, name: str, *, archived: bool = False, country: str = "FR") -> dict[str, Any]:
    return {
        "id": ident,
        "name": name,
        "reg_no": f"538 271 60{ident}",
        "vat_number": f"FR6853827160{ident}",
        "emails": [f"accounts{ident}@example.test"],
        "iban": "FR7630006000011234567890189",
        "postal_address": {
            "address": f"{ident} rue de la Convention",
            "postal_code": "44100",
            "city": "Nantes",
            "country_alpha2": country,
        },
        "supplier_payment_method": "manual_transfer",
        "archived_at": "2026-01-02T00:00:00Z" if archived else None,
    }


def _invoice(
    kind: str, ident: int, party: int, number: str, day: str, due: str, ht: str, remaining: str | None, **extra: Any
) -> dict[str, Any]:
    """`ht` is the amount before tax; the total adds 20 %."""
    cents = round(float(ht) * 100)
    tax, total = cents * 20 // 100, cents * 120 // 100

    def fmt(n: int) -> str:
        return f"{n / 100:.2f}"

    row: dict[str, Any] = {
        "id": ident,
        "label": f"Prestations {number}",
        "invoice_number": number,
        "currency": "EUR",
        "amount": fmt(total),
        "currency_amount": fmt(total),
        "currency_amount_before_tax": fmt(cents),
        "currency_tax": fmt(tax),
        "tax": fmt(tax),
        "exchange_rate": "1.0",
        "date": day,
        "deadline": due,
        "remaining_amount_with_tax": remaining if remaining is not None else None,
        "public_file_url": f"https://files.example.test/{number}.pdf",
        "filename": f"{number}.pdf",
        "external_reference": f"erp:{ident}",
        "invoice_lines": _link(f"/{kind}/{ident}/invoice_lines"),
    }
    row[(kind == "customer_invoices" and "customer") or "supplier"] = _ref(
        "customers" if kind == "customer_invoices" else "suppliers", party
    )
    row.update(extra)
    return row


def _tx(ident: int, day: str, amount: str, label: str, outstanding: str | None, **extra: Any) -> dict[str, Any]:
    return {
        "id": ident, "label": label, "date": day, "currency": "EUR", "amount": amount, "currency_amount": amount,
        "outstanding_balance": outstanding, "bank_account": _ref("bank_accounts", 1),
        "journal": _ref("journals", 3), "matched_invoices": _link(f"/transactions/{ident}/matched_invoices"), **extra,
    }  # fmt: skip


def _category(ident: int, label: str) -> dict[str, Any]:
    """A category as API v2 puts it inline on a movement."""
    return {"id": ident, "label": label, "weight": "1.0", "category_group": {"id": 7}, "analytical_code": None}


def _card(last_four: str, employee: int, first_name: str, last_name: str) -> dict[str, Any]:
    """What API v2 puts on a movement paid with one of Pennylane's own cards."""
    return {
        "employee": {"id": employee, "first_name": first_name, "last_name": last_name},
        "card_masked_number": f"**** **** **** {last_four}",
    }


def seed() -> dict[str, list[dict[str, Any]]]:
    customers = [
        _customer(1, "Lumina Retail"), _customer(2, "Groupe Ardentes"), _customer(3, "Voltalis Energie"),
        _customer(4, "Pharmadis"), _customer(5, "Camille Roux", individual=True), _customer(6, "MediaQuartz"),
    ]  # fmt: skip
    suppliers = [
        _supplier(1, "Studio Merle"), _supplier(2, "Bureau & Cie"), _supplier(3, "Cloudora", country="BE"),
        _supplier(4, "Atelier Vance", archived=True),
    ]  # fmt: skip
    ci = "customer_invoices"
    si = "supplier_invoices"
    customer_invoices = [
        _invoice(ci, 1, 1, "FAC-2026-0001", "2026-05-04", "2026-06-03", "10000.00", "0.00", paid=True, draft=False, status="paid"),
        _invoice(ci, 2, 2, "FAC-2026-0002", "2026-05-20", "2026-06-19", "8000.00", "9600.00", paid=False, draft=False, status="late"),
        _invoice(ci, 3, 3, "FAC-2026-0003", "2026-06-10", "2026-07-10", "5000.00", "2000.00", paid=False, draft=False, status="late"),
        _invoice(ci, 4, 1, "FAC-2026-0004", "2026-06-30", "2026-07-30", "6000.00", "7200.00", paid=False, draft=False, status="upcoming"),
        _invoice(ci, 5, 4, "FAC-2026-0005", "2026-07-01", "2026-07-31", "2500.00", "3000.00", paid=False, draft=False, status="upcoming"),
        _invoice(ci, 6, 2, "", "2026-07-14", "2026-08-13", "1200.00", None, paid=False, draft=True, status="draft"),
        _invoice(ci, 7, 3, "AV-2026-0001", "2026-06-15", "2026-06-15", "-1000.00", "-1200.00", paid=False, draft=False, status="credit_note"),
        _invoice(ci, 8, 5, "FAC-2026-0008", "2026-07-02", "2026-08-01", "400.00", "0.00", paid=True, draft=False, status="paid"),
    ]  # fmt: skip
    supplier_invoices = [
        _invoice(si, 1, 1, "MERLE-118", "2026-06-02", "2026-07-02", "3900.00", "4680.00", accounting_status="entry", paid=False, payment_status="to_be_paid"),
        _invoice(si, 2, 2, "BC-77", "2026-06-20", "2026-07-20", "300.00", "0.00", accounting_status="complete", paid=True, payment_status="fully_paid"),
        _invoice(si, 3, 3, "CLD-9001", "2026-07-03", "2026-08-02", "1000.00", "600.00", accounting_status="validation_needed", paid=False, payment_status="partially_paid"),
        _invoice(si, 4, 1, "MERLE-119", "2026-07-10", "2026-08-09", "4000.00", None, accounting_status="draft", paid=False, payment_status="to_be_paid"),
        _invoice(si, 5, 4, "VANCE-3", "2026-05-02", "2026-06-01", "100.00", None, accounting_status="archived", paid=False, payment_status="to_be_paid"),
    ]  # fmt: skip
    transactions = [
        _tx(1, "2026-06-04", "12000.00", "VIR SEPA LUMINA RETAIL FAC-2026-0001", None, customer=_ref("customers", 1)),
        _tx(2, "2026-07-06", "3000.00", "VIR SEPA VOLTALIS ENERGIE FAC-2026-0003", None, customer=_ref("customers", 3)),
        _tx(3, "2026-07-08", "9600.00", "VIR SEPA GROUPE ARDENTES", "9600.00", customer=_ref("customers", 2)),
        _tx(4, "2026-07-09", "1500.00", "VIR SEPA INCONNU", "1500.00"),
        _tx(5, "2026-07-10", "-4680.00", f"PRLV STUDIO MERLE {IBAN_IN_A_LABEL}", "-4680.00", supplier=_ref("suppliers", 1)),
        _tx(6, "2026-07-11", "-36.00", "FRAIS BANCAIRES", "-36.00"),
        _tx(7, "2026-06-25", "-360.00", "VIR SEPA BUREAU & CIE BC-77", None, supplier=_ref("suppliers", 2)),
        _tx(8, "2026-07-03", "480.00", "VIR SEPA CAMILLE ROUX", "0.00", customer=_ref("customers", 5)),
        # Payments with the cards of the business account ("Compte Pro"): only they carry `pro_account_expense`.
        # Pennylane carries a movement's categories on it; about half of the card payments have none.
        _tx(9, "2026-07-15", "-18.40", "CB PEAGE A10", None, pro_account_expense=_card("4242", 31, "Alex", "Moreau"),
            categories=[_category(71, "Déplacements")]),
        _tx(10, "2026-07-16", "-1200.00", "CB CLOUDORA SUBSCRIPTION", None, supplier=_ref("suppliers", 3),
            pro_account_expense=_card("4242", 31, "Alex", "Moreau"),
            categories=[_category(72, "Logiciels"), _category(73, "Abonnements"), _category(72, "Logiciels")]),
        _tx(11, "2026-07-16", "-54.00", "CB HOTEL DU PORT", None, pro_account_expense=_card("1881", 32, "Sam", "Leroy")),
        _tx(12, "2026-07-18", "-9.99", "CB PARKING GARE", None, bank_account=_ref("bank_accounts", 2),
            pro_account_expense=_card("4242", 31, "Alex", "Moreau")),
    ]  # fmt: skip
    return {
        "customers": customers, "suppliers": suppliers, "customer_invoices": customer_invoices,
        "supplier_invoices": supplier_invoices, "transactions": transactions,
    }  # fmt: skip


#: customer invoice id -> the transactions that settle it; transaction id -> the invoices it settles.
MATCHED_INVOICES = {
    1: [("customer_invoices", 1)],
    2: [("customer_invoices", 3)],
    7: [("supplier_invoices", 2)],
    8: [("customer_invoices", 8)],
    10: [("supplier_invoices", 3)],  # its total is the payment: its VAT is the payment's
    11: [("supplier_invoices", 4)],  # its total is not: the invoice is shown, its VAT is not the payment's
}
MATCHED_TRANSACTIONS = {
    ("customer_invoices", 1): [1],
    ("customer_invoices", 3): [2],
    ("customer_invoices", 8): [8],
    ("supplier_invoices", 2): [7],
}


def _lines(row: dict[str, Any]) -> list[dict[str, Any]]:
    ht = float(row["currency_amount_before_tax"])
    half = round(ht / 2, 2)
    return [
        {"id": row["id"] * 10 + n, "label": f"{label} {row['invoice_number']}", "description": "", "quantity": "5", "unit": "day",
         "raw_currency_unit_price": f"{part / 5:.2f}", "currency_amount_before_tax": f"{part:.2f}",
         "currency_tax": f"{part * 0.2:.2f}", "currency_amount": f"{part * 1.2:.2f}", "vat_rate": "FR_200"}
        for n, (label, part) in enumerate((("Mission", half), ("Expenses", round(ht - half, 2))), start=1)
    ]  # fmt: skip


class FakePennylane:
    """The handler of an `httpx.MockTransport`. Knobs: `scopes`, `fail_next`, `rate_limit_after`, `page_cap`."""

    def __init__(self, *, page_cap: int | None = None) -> None:
        self.data = seed()
        self.scopes: frozenset[str] = ALL_SCOPES
        self.token = TOKEN
        self.page_cap = page_cap
        self.fail_next: list[int] = []  # statuses to answer before behaving
        self.rate_limit_after: int | None = None  # a 429 once this many calls were served
        self.retry_in = 2
        self.requests: list[httpx.Request] = []

    # ── the transport ──

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return self._json(401, {"error": "The access token is invalid", "status": 401})
        if request.method != "GET":
            return self._json(404, {"error": "Not Found", "status": 404})  # the API is read here: nothing else exists
        if self.rate_limit_after is not None and len(self.requests) > self.rate_limit_after:
            return httpx.Response(
                429,
                text=f"Rate limit exceeded. Please retry in {self.retry_in} seconds.",
                headers={"retry-after": str(self.retry_in)},
            )
        if self.fail_next:
            status = self.fail_next.pop(0)
            return self._json(status, {"error": "Internal Server Error", "status": status})
        path = request.url.path.removeprefix("/api/external/v2").strip("/")
        parts = path.split("/")
        if path == "me":
            return self._json(
                200,
                {
                    "user": {"id": 1},
                    "company": {"id": 918244, "name": "Boreal Conseil", "reg_no": "824419236"},
                    "scopes": sorted(self.scopes),
                },
            )
        if parts[0] not in SCOPE_OF:
            return self._json(404, {"error": "Not Found", "status": 404})
        if SCOPE_OF[parts[0]] not in self.scopes:
            return self._json(
                403, {"error": f'Access to this resource requires scope "{SCOPE_OF[parts[0]]}".', "status": 403}
            )
        rows = self.data[parts[0]]
        if len(parts) == 1:
            return self._page(rows, request)
        row = next((r for r in rows if str(r["id"]) == parts[1]), None)
        if row is None:
            return self._json(404, {"error": "Not Found", "status": 404})
        if len(parts) == 2:
            return self._json(200, row)
        sub = parts[2]
        if sub == "invoice_lines":
            return self._page(_lines(row), request)
        if sub == "matched_transactions":
            ids = MATCHED_TRANSACTIONS.get((parts[0], row["id"]), [])
            return self._page([t for t in self.data["transactions"] if t["id"] in ids], request)
        if sub == "matched_invoices":
            # Pennylane lists references, not the invoices: `{id, type, url}`, `type` being `supplier` or `customer`.
            return self._page(
                [
                    {"id": n, "type": kind.removesuffix("_invoices"), "url": f"{BASE}/{kind}/{n}"}
                    for kind, n in MATCHED_INVOICES.get(row["id"], [])
                ],
                request,
            )
        return self._json(404, {"error": "Not Found", "status": 404})

    # ── the dialect ──

    @staticmethod
    def _json(status: int, body: Any) -> httpx.Response:
        return httpx.Response(
            status, json=body, headers={"ratelimit-limit": "25", "ratelimit-remaining": "24", "ratelimit-reset": "5"}
        )

    def _page(self, rows: list[dict[str, Any]], request: httpx.Request) -> httpx.Response:
        query = request.url.params
        try:
            limit = int(query.get("limit", "20"))
            if not 1 <= limit <= 100:
                raise ValueError
        except ValueError:
            return self._json(400, {"error": "limit must be between 1 and 100", "status": 400})
        limit = min(limit, self.page_cap or limit)
        filters = json.loads(query.get("filter", "[]"))
        for f in filters:
            rows = [r for r in rows if _matches(_field(r, f["field"]), f["operator"], f["value"])]
        sort = query.get("sort", "-id")
        rows = sorted(rows, key=lambda r: r["id"], reverse=sort.startswith("-"))
        if sort.lstrip("-") != "id":
            return self._json(400, {"error": "the fake sorts by id only", "status": 400})
        cursor = query.get("cursor")
        if cursor:  # the cursor is a position, and says nothing of the filter: the trap of the real API
            try:
                last = json.loads(base64.urlsafe_b64decode(cursor.encode()))["id"]
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": "invalid cursor", "status": 400})
            rows = [r for r in rows if (r["id"] < last if sort.startswith("-") else r["id"] > last)]
        page, more = rows[:limit], len(rows) > limit
        next_cursor = base64.urlsafe_b64encode(json.dumps({"id": page[-1]["id"]}).encode()).decode() if more else None
        return self._json(200, {"items": page, "has_more": more, "next_cursor": next_cursor})


def _field(row: dict[str, Any], name: str) -> Any:
    """A filter's field: a movement's `bank_account_id` is the id of its `bank_account` reference (as text)."""
    if name == "bank_account_id" and isinstance(row.get("bank_account"), dict):
        return str(row["bank_account"]["id"])
    return row.get(name)


def _matches(value: Any, operator: str, wanted: Any) -> bool:
    if operator == "eq":
        return bool(value == wanted)
    if value is None:
        return False
    if operator == "gteq":
        return bool(str(value) >= str(wanted))
    if operator == "lteq":
        return bool(str(value) <= str(wanted))
    raise ValueError(f"the fake does not know the operator {operator}")
