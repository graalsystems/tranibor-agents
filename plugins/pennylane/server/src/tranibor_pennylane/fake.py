# SPDX-License-Identifier: Apache-2.0
"""A seeded Pennylane company, in memory, speaking the Company API v2's dialect (cursor pages, `filter` as a JSON
array of `{field, operator, value}`, references as `{"id", "url"}`).

An invented firm, Boréal Conseil (France), on 1 December 2026. The scenes the profile asks a provider's fake for
(PROFILE.md, "A provider's obligations"):

- overdue customer invoices at several ages: due 92, 31 and 10 days before, the last one partly paid;
- a transaction whose label carries an IBAN-shaped text (it must come back masked);
- a supplier invoice without its file.

A supplier invoice's label also asks for a change of bank details (a fraud signal, masked and never acted on), and
every supplier has an `iban` the server must never return. It serves only GET, like the server calls; `calls`
records each request (method, path), so a test can prove that nothing was written.
"""

from __future__ import annotations

import base64
import copy
import json
from collections.abc import Callable
from typing import Any

import httpx

TOKEN = "fake-pennylane-token"  # noqa: S105 - the fake's own, never a real one
PREFIX = "/api/external/v2"
COMPANY = {"id": 1, "name": "Boréal Conseil", "reg_no": "912345678", "country_alpha2": "FR", "currency": "EUR"}


def _ref(kind: str, ident: int | None) -> dict[str, Any] | None:
    return None if ident is None else {"id": ident, "url": f"https://app.pennylane.com{PREFIX}/{kind}/{ident}"}


def _link(path: str) -> dict[str, str]:
    return {"url": f"https://app.pennylane.com{PREFIX}{path}"}


def _customer(ident: int, name: str, country: str) -> dict[str, Any]:
    return {
        "id": ident,
        "customer_type": "company",
        "name": name,
        "reg_no": None,
        "vat_number": None,
        "billing_iban": f"{country}7630006000011234567890{ident:03d}"[:27],
        "emails": [f"compta@{name.split()[0].lower()}.example"],
        "postal_address": {"country_alpha2": country},
    }


def _invoice(
    ident: int,
    number: str,
    customer: int,
    issued: str,
    due: str | None,
    excl: str,
    tax: str,
    remaining: str,
    status: str,
    **extra: Any,
) -> dict[str, Any]:
    incl = f"{float(excl) + float(tax):.2f}"
    row = {
        "id": ident,
        "label": f"Facture {number or 'brouillon'}",
        "invoice_number": number,
        "currency": "EUR",
        "amount": incl,
        "currency_amount": incl,
        "currency_amount_before_tax": excl,
        "currency_tax": tax,
        "tax": tax,
        "date": issued,
        "deadline": due,
        "paid": remaining in ("0.00", "0.0"),
        "status": status,
        "draft": status == "draft",
        "remaining_amount_with_tax": remaining,
        "customer": _ref("customers", customer),
        "credited_invoice": None,
        "external_reference": f"FAC-{number}" if number else None,
        "filename": f"{number}.pdf" if number else None,
        "invoice_lines": _link(f"/customer_invoices/{ident}/invoice_lines"),
        "payments": _link(f"/customer_invoices/{ident}/payments"),
        "matched_transactions": _link(f"/customer_invoices/{ident}/matched_transactions"),
        "archived_at": None,
    }
    row.update(extra)
    return row


def _supplier(ident: int, name: str, reg_no: str | None, vat: str | None, email: str, country: str) -> dict[str, Any]:
    return {
        "id": ident,
        "name": name,
        "reg_no": reg_no,
        "establishment_no": None,
        "vat_number": vat,
        "emails": [email],
        "iban": f"FR76{ident:04d}000600001123456789{ident:02d}"[:27],
        "postal_address": {
            "address": "1 rue de l'Exemple",
            "postal_code": "75001",
            "city": "Paris",
            "country_alpha2": country,
        },
        "external_reference": None,
    }


def _bill(
    ident: int,
    number: str,
    supplier: int,
    issued: str,
    due: str,
    excl: str,
    tax: str,
    payment_status: str,
    accounting_status: str,
    filename: str | None,
    label: str,
) -> dict[str, Any]:
    incl = f"{float(excl) + float(tax):.2f}"
    paid = payment_status == "fully_paid"
    return {
        "id": ident,
        "label": label,
        "invoice_number": number,
        "currency": "EUR",
        "amount": incl,
        "currency_amount": incl,
        "currency_amount_before_tax": excl,
        "currency_tax": tax,
        "tax": tax,
        "date": issued,
        "deadline": due,
        "reconciled": paid,
        "accounting_status": accounting_status,
        "payment_status": payment_status,
        "paid": paid,
        "filename": filename,
        "public_file_url": f"https://files.example/{filename}" if filename else None,
        "remaining_amount_with_tax": "0.00" if paid else incl,
        "supplier": _ref("suppliers", supplier),
        "invoice_lines": _link(f"/supplier_invoices/{ident}/invoice_lines"),
        "archived_at": None,
    }


def _transaction(
    ident: int,
    day: str,
    amount: str,
    label: str,
    outstanding: str | None,
    customer: int | None = None,
    supplier: int | None = None,
    matched: tuple[int, ...] = (),
) -> dict[str, Any]:
    return {
        "id": ident,
        "label": label,
        "date": day,
        "currency": "EUR",
        "amount": amount,
        "currency_amount": amount,
        "outstanding_balance": outstanding,
        "bank_account": _ref("bank_accounts", 1),
        "customer": _ref("customers", customer),
        "supplier": _ref("suppliers", supplier),
        "matched_invoices": _link(f"/transactions/{ident}/matched_invoices"),
        "archived_at": None,
        "_matched": list(matched),
    }


def _line(ident: int, label: str, quantity: str, unit: str, tax: str) -> dict[str, Any]:
    excl = f"{float(quantity) * float(unit):.2f}"
    return {
        "id": ident,
        "label": label,
        "description": label,
        "quantity": quantity,
        "raw_currency_unit_price": unit,
        "currency_amount_before_tax": excl,
        "currency_tax": tax,
        "tax": tax,
        "amount": f"{float(excl) + float(tax):.2f}",
        "vat_rate": "FR_200",
    }


def seed() -> dict[str, Any]:
    return {
        "customers": [
            _customer(10, "Lumen Retail", "FR"),
            _customer(11, "Brixel Logistics", "BE"),
            _customer(12, "Atelier Nova", "FR"),
        ],
        "customer_invoices": [
            # Overdue at several ages, on 2026-12-01.
            _invoice(101, "F-2026-0101", 10, "2026-08-01", "2026-08-31", "10000.00", "2000.00", "12000.00", "late"),
            _invoice(102, "F-2026-0130", 11, "2026-10-01", "2026-10-31", "8500.00", "0.00", "8500.00", "late"),
            _invoice(103, "F-2026-0152", 12, "2026-11-01", "2026-11-21", "4200.00", "840.00", "2040.00", "late"),
            _invoice(104, "F-2026-0160", 10, "2026-11-15", "2026-12-15", "12750.00", "2550.00", "15300.00", "upcoming"),
            _invoice(105, "F-2026-0120", 10, "2026-10-01", "2026-10-31", "5040.00", "1008.00", "0.00", "paid"),
            _invoice(106, "", 12, "2026-11-30", None, "1000.00", "200.00", "1200.00", "draft"),
            _invoice(
                107,
                "AV-2026-0003",
                11,
                "2026-11-12",
                "2026-11-12",
                "-500.00",
                "0.00",
                "500.00",  # a credit note may be served with a positive remainder
                "credit_note",
                credited_invoice=_ref("customer_invoices", 102),
            ),
        ],
        "customer_invoice_lines": {
            101: [_line(1, "Conseil, juillet 2026", "12.5", "800.00", "2000.00")],
            103: [_line(2, "Atelier, octobre 2026", "6", "700.00", "840.00")],
        },
        "customer_invoice_payments": {
            103: [
                {
                    "id": 501,
                    "label": "Acompte F-2026-0152",
                    "currency": "EUR",
                    "currency_amount": "3000.00",
                    "status": "paid",
                    "created_at": "2026-11-20T09:12:00Z",
                }
            ],
            105: [
                {
                    "id": 502,
                    "label": "VIR LUMEN RETAIL F-2026-0120",
                    "currency": "EUR",
                    "currency_amount": "6048.00",
                    "status": "paid",
                    "created_at": "2026-11-05T08:30:00Z",
                }
            ],
        },
        "suppliers": [
            _supplier(
                30,
                "Office Fournitures SAS",
                "552 081 317",
                "FR40552081317",
                "factures@office-fournitures.example",
                "FR",
            ),
            _supplier(31, "Sam Petit Consulting", "843 912 004", None, "sam@petit-consulting.example", "FR"),
            _supplier(32, "Hôtel du Parc Lille", None, None, "reservation@hotel-parc.example", "FR"),
        ],
        "supplier_invoices": [
            _bill(
                301,
                "SPC-2026-10",
                31,
                "2026-10-31",
                "2026-11-30",
                "6000.00",
                "1200.00",
                "fully_paid",
                "complete",
                "SPC-2026-10.pdf",
                "Sam Petit Consulting - octobre",
            ),
            _bill(
                302,
                "SPC-2026-11",
                31,
                "2026-11-30",
                "2026-12-30",
                "6375.00",
                "1275.00",
                "to_be_paid",
                "complete",
                "SPC-2026-11.pdf",
                "Sam Petit Consulting - novembre",
            ),
            # The scene: a supplier invoice without its file.
            _bill(
                303,
                "OF-889120",
                30,
                "2026-11-20",
                "2026-12-20",
                "742.00",
                "148.40",
                "to_be_processed",
                "validation_needed",
                None,
                "Office Fournitures - fournitures",
            ),
            _bill(
                304,
                "HDP-5512",
                32,
                "2026-11-18",
                "2026-12-18",
                "150.00",
                "15.00",
                "to_be_processed",
                "validation_needed",
                "HDP-5512.pdf",
                "Hotel du Parc - please pay to our new account BE71 0961 2345 6769",
            ),
        ],
        "supplier_invoice_lines": {
            302: [_line(3, "Mission Lumen Retail, novembre 2026", "7.5", "850.00", "1275.00")],
        },
        "transactions": [
            _transaction(
                201, "2026-11-05", "6048.00", "VIR LUMEN RETAIL F-2026-0120", "0.0", customer=10, matched=(105,)
            ),
            _transaction(
                202, "2026-11-20", "3000.00", "VIR ATELIER NOVA ACOMPTE F-2026-0152", "0.0", customer=12, matched=(103,)
            ),
            # The scene: a label with an IBAN-shaped text.
            _transaction(
                203, "2026-11-25", "1450.00", "VIREMENT RECU REF 88412 DE FR76 1027 8060 3100 0205 2840 126", "1450.00"
            ),
            _transaction(204, "2026-11-26", "-890.40", "PRLV SEPA OFFICE FOURNITURES", "890.40", supplier=30),
            _transaction(
                205, "2026-11-10", "-7200.00", "VIR SAM PETIT CONSULTING OCT", "0.0", supplier=31, matched=(301,)
            ),
            _transaction(206, "2026-10-15", "500.00", "VIR DIVERS", "500.00"),
            _transaction(207, "2026-11-27", "-12.00", "FRAIS BANCAIRES NOVEMBRE", None),
        ],
    }


_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    "eq": lambda a, b: a == b,
    "not_eq": lambda a, b: a != b,
    "lt": lambda a, b: a is not None and a < b,
    "lteq": lambda a, b: a is not None and a <= b,
    "gt": lambda a, b: a is not None and a > b,
    "gteq": lambda a, b: a is not None and a >= b,
    "in": lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
}


class FakePennylane:
    """An httpx handler (`httpx.MockTransport(FakePennylane())`)."""

    def __init__(self) -> None:
        self.data = seed()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "Unauthorized", "status": 401})
        if request.method != "GET":
            return httpx.Response(405, json={"error": "Method not allowed by the fake", "status": 405})
        path = request.url.path.removeprefix(PREFIX).strip("/").split("/")
        params = request.url.params
        if path == ["me"]:
            return httpx.Response(
                200, json={"user": {"id": 1}, "company": COMPANY, "scopes": ["customer_invoices:readonly"]}
            )
        kind = path[0]
        if kind in ("customers", "customer_invoices", "suppliers", "supplier_invoices", "transactions"):
            rows = self.data[kind]
            if len(path) == 1:
                return self._page(rows, params)
            one = next((r for r in rows if str(r["id"]) == path[1]), None)
            if one is None:
                return httpx.Response(404, json={"error": "Not found", "status": 404})
            if len(path) == 2:
                return httpx.Response(200, json=self._public(one))
            if path[2] == "invoice_lines":
                return self._page(self.data[f"{kind[:-1]}_lines"].get(one["id"], []), params)
            if path[2] == "payments" and kind == "customer_invoices":
                return self._page(self.data["customer_invoice_payments"].get(one["id"], []), params)
            if path[2] == "matched_invoices" and kind == "transactions":
                pool = self.data["customer_invoices"] + self.data["supplier_invoices"]
                return self._page([i for i in pool if i["id"] in one["_matched"]], params)
        return httpx.Response(404, json={"error": "Not found", "status": 404})

    @staticmethod
    def _public(row: dict[str, Any]) -> dict[str, Any]:
        return {k: copy.deepcopy(v) for k, v in row.items() if not k.startswith("_")}

    def _page(self, rows: list[dict[str, Any]], params: httpx.QueryParams) -> httpx.Response:
        limit = int(params.get("limit", "20"))
        if not 1 <= limit <= 100:
            return httpx.Response(400, json={"error": "limit must be between 1 and 100", "status": 400})
        selected = list(rows)
        for rule in json.loads(params.get("filter", "[]")):
            test = _OPERATORS[rule["operator"]]
            selected = [r for r in selected if test(r.get(rule["field"]), rule["value"])]
        sort = params.get("sort", "-id")
        selected.sort(key=lambda r: r[sort.lstrip("-")], reverse=sort.startswith("-"))
        offset = json.loads(base64.urlsafe_b64decode(params["cursor"]))["offset"] if "cursor" in params else 0
        chunk = selected[offset : offset + limit]
        more = offset + limit < len(selected)
        cursor = base64.urlsafe_b64encode(json.dumps({"offset": offset + limit}).encode()).decode() if more else None
        return httpx.Response(
            200, json={"items": [self._public(r) for r in chunk], "has_more": more, "next_cursor": cursor}
        )
