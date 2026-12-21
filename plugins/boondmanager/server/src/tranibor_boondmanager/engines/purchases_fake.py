# SPDX-License-Identifier: Apache-2.0
"""`purchases/purchases@1` on a seeded, in-memory BoondManager: the fake the tests and the platform's evaluations use.

Boréal Conseil is a fictional consultancy with two business cards, each with its purchase for 2026 (twelve monthly
payments, as BoondManager generates them), and one purchase that is not a card's. What the seed holds, by month of
`CB BOR SL 2026`, so every branch of `record_card_month` has a month to play on: September has two payments (a person
added one), October was filled in by hand (a number and a document, no marker), November was recorded by this
platform (its marker in the comments). Every write is logged (`writes`), every document kept with its bytes.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from decimal import Decimal

from ..errors import NotFound
from ..profile import money
from ..purchases import (
    METHOD_CARD,
    STATE_SCHEDULED,
    NewPurchase,
    PaymentRecord,
    PaymentWrite,
    PurchaseRecord,
    Words,
    marker_line,
    month_bounds,
)

WORDS = Words(
    payment_states=[
        ("0", "Forecast"),
        ("3", "Scheduled (upcoming)"),
        ("1", "Confirmed - transfer to make"),
        ("6", "Confirmed - transfer done"),
        ("4", "Upcoming withdrawal"),
        ("5", "Paid - invoice to retrieve"),
        ("2", "Paid - complete file"),
    ],
    purchase_states=[("0", "Draft"), ("1", "Validated")],
    purchase_types=[("2", "Software and licences"), ("3", "Premises"), ("41", "Management: expenses")],
    payment_methods=[("1", "Transfer"), ("2", "Direct debit"), ("3", "Card")],
)
AGENCIES = [("1", "Head office"), ("2", "North agency")]


def _card_purchase(identifier: str, title: str, year: int, forecast: str) -> PurchaseRecord:
    return PurchaseRecord(
        id=identifier,
        title=title,
        reference=f"ACH-{year}-{int(identifier):03d}",
        type_id="41",
        state_id="1",
        agency_id="1",
        agency_name="Head office",
        company_id="90",
        contact_id="91",
        main_manager_id="12",
        date=f"{year}-01-01",
        start_date=f"{year}-01-01",
        end_date=f"{year}-12-31",
        forecast_excl_tax=forecast,
        tax_rate="20",
        subscription="1",
        payment_method=METHOD_CARD,
        quantity="12",
    )


def _schedule(purchase: PurchaseRecord, first_id: int) -> list[PaymentRecord]:
    """One scheduled payment per month, at the forecast, as BoondManager generates them."""
    year = int((purchase.start_date or "2026")[:4])
    forecast = Decimal(purchase.forecast_excl_tax or "0")
    rate = Decimal(purchase.tax_rate or "0")
    out = []
    for month in range(1, 13):
        start, end = month_bounds(f"{year}-{month:02d}")
        out.append(
            PaymentRecord(
                id=str(first_id + month - 1),
                date=start,
                start_date=start,
                end_date=end,
                state_id=STATE_SCHEDULED,
                amount_excl_tax=money(forecast),
                amount_incl_tax=money(forecast * (1 + rate / 100)),
                number="",
                files=0,
                comments="",
            )
        )
    return out


def _seed() -> tuple[dict[str, PurchaseRecord], dict[str, list[PaymentRecord]]]:
    am = _card_purchase("401", "CB BOR AM 2026", 2026, "1500")
    sl = _card_purchase("402", "CB BOR SL 2026", 2026, "800")
    rent = replace(
        _card_purchase("403", "Office rent 2026", 2026, "2900"),
        type_id="3",
        payment_method="1",
        company_id="93",
    )
    payments = {"401": _schedule(am, 5001), "402": _schedule(sl, 5101), "403": _schedule(rent, 5201)}
    sl_months = payments["402"]
    # September: a person added a second payment to the month.
    sl_months.append(replace(sl_months[8], id="5199", amount_excl_tax="35.00", amount_incl_tax="42.00"))
    # October: filled in by hand.
    sl_months[9] = replace(
        sl_months[9], state_id="2", number="NA", files=1, amount_excl_tax="612.40", amount_incl_tax="612.40"
    )
    # November: recorded by this platform earlier.
    sl_months[10] = replace(
        sl_months[10],
        state_id="5",
        number="NA",
        files=1,
        amount_excl_tax="388.10",
        amount_incl_tax="388.10",
        comments="Relevé carte 11/2026 - CB BOR SL 2026\n\n" + marker_line("an-earlier-action"),
    )
    return {p.id: p for p in (am, sl, rent)}, payments


class FakePurchases:
    name = "fake"

    def __init__(self) -> None:
        self.records, self.by_purchase = _seed()
        self.documents: dict[str, dict[str, object]] = {}
        self.writes: list[dict[str, object]] = []
        self._next_purchase = 500
        self._next_payment = 6000
        self._next_document = 700

    async def words(self) -> Words:
        return WORDS

    async def agencies(self) -> list[tuple[str, str]]:
        return list(AGENCIES)

    async def search_purchases(self, text: str) -> list[PurchaseRecord]:
        words = text.casefold().split()
        return [p for p in self.records.values() if all(w in p.title.casefold() for w in words)]

    async def purchase(self, purchase_id: str) -> PurchaseRecord:
        if purchase_id not in self.records:
            raise NotFound(f"purchase {purchase_id} does not exist")
        return self.records[purchase_id]

    async def payments(self, purchase_id: str, *, details_for: str | None) -> list[PaymentRecord]:
        await self.purchase(purchase_id)
        rows = copy.deepcopy(self.by_purchase.get(purchase_id, []))
        # The listing row has no comments, as BoondManager's tab is assumed to: only the detailed ones carry them.
        return [r if details_for in ("*", r.month) else replace(r, comments=None) for r in rows]

    def _find(self, payment_id: str) -> tuple[str, int]:
        for purchase_id, rows in self.by_purchase.items():
            for index, row in enumerate(rows):
                if row.id == payment_id:
                    return purchase_id, index
        raise NotFound(f"payment {payment_id} does not exist")

    async def payment(self, payment_id: str) -> PaymentRecord:
        purchase_id, index = self._find(payment_id)
        return self.by_purchase[purchase_id][index]

    async def create_purchase(self, new: NewPurchase) -> str:
        self._next_purchase += 1
        identifier = str(self._next_purchase)
        record = PurchaseRecord(
            id=identifier,
            title=new.title,
            reference=f"ACH-{new.start_date[:4]}-{int(identifier):03d}",
            type_id=new.type_id,
            state_id=new.state_id,
            agency_id=new.agency_id,
            agency_name=dict(AGENCIES).get(new.agency_id or ""),
            company_id=new.company_id,
            contact_id=new.contact_id,
            main_manager_id=new.main_manager_id,
            date=new.start_date,
            start_date=new.start_date,
            end_date=new.end_date,
            forecast_excl_tax=new.forecast_excl_tax,
            tax_rate=new.tax_rate,
            subscription=new.subscription,
            payment_method=new.payment_method,
            quantity=new.quantity,
        )
        self.records[identifier] = record
        generated = _schedule(record, self._next_payment + 1) if new.subscription == "1" else []
        self._next_payment += len(generated)
        self.by_purchase[identifier] = generated
        self.writes.append({"operation": "create_purchase", "purchase_id": identifier, "title": new.title})
        return identifier

    async def create_payment(self, purchase_id: str, write: PaymentWrite) -> str:
        await self.purchase(purchase_id)
        self._next_payment += 1
        identifier = str(self._next_payment)
        record = PaymentRecord(id=identifier, date=write.date, start_date=write.start_date, end_date=write.end_date)
        self.by_purchase.setdefault(purchase_id, []).append(_written(record, write))
        self.writes.append({"operation": "create_payment", "purchase_id": purchase_id, "payment_id": identifier})
        return identifier

    async def update_payment(self, payment_id: str, write: PaymentWrite) -> None:
        purchase_id, index = self._find(payment_id)
        rows = self.by_purchase[purchase_id]
        rows[index] = _written(rows[index], write)
        self.writes.append({"operation": "update_payment", "payment_id": payment_id, "state": write.state_id})

    async def attach_document(self, payment_id: str, filename: str, content: bytes) -> str | None:
        purchase_id, index = self._find(payment_id)
        self._next_document += 1
        identifier = f"{self._next_document}_proof"
        self.documents[identifier] = {"payment_id": payment_id, "name": filename, "content": content}
        rows = self.by_purchase[purchase_id]
        rows[index] = replace(rows[index], files=rows[index].files + 1)
        self.writes.append({"operation": "attach_document", "payment_id": payment_id, "name": filename})
        return identifier


def _written(record: PaymentRecord, write: PaymentWrite) -> PaymentRecord:
    return replace(
        record,
        state_id=write.state_id,
        amount_excl_tax=write.amount_excl_tax,
        amount_incl_tax=write.amount_incl_tax,
        number=write.number,
        comments=write.comments,
    )
