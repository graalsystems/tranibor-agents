# SPDX-License-Identifier: Apache-2.0
"""`purchases/purchases@1` on BoondManager's REST API: purchases ("achats"), their payments, a document on a payment.

What was READ on a production tenant (2026-12-21, read only), and what this engine does with it:

- **A card's purchase** (`GET /purchases/{id}/information`): `title`, `typeOf`, `subscription` 1 (monthly), `state`,
  `startDate`/`endDate`, `quantity`, `amountExcludingTax` (the forecast of one month), `taxRate`, `paymentMethod`,
  relationships `agency`, `company`, `contact`, `mainManager`. Its payments are its tab `GET /purchases/{id}/payments`.
- **A payment** (`GET /payments/{id}`): `date`, `startDate`/`endDate` (the month), `state`, `paymentMethod`,
  `taxRate`, `taxRates`, `number`, `expectedDate`, `forceExpectedDate`, `performedDate`, `amountExcludingTax`,
  `amountIncludingTax`, `informationComments`; relationships `purchase`, `files` (documents), `providerInvoice`. There
  is no `/payments/{id}/information` (404). Whether the tab's rows carry the comments and the files is NOT known: a
  row without `informationComments` is read again in detail when its month is asked for.
- **The codes** come from `/application/dictionary` (`setting.state.payment`, `setting.state.purchase`,
  `setting.typeOf.purchase`, `setting.paymentMethod`), read once an hour at most; the agencies from `/agencies`.

What was NOT run against a real tenant (the vendor's documentation lists the routes, not their bodies): `POST
/purchases`, `POST /payments`, `PUT /payments/{id}` and `POST /documents`. Their bodies are JSON:API as every other
write of this server sends them and as a third-party client documents them (`POST /documents` multipart: `parentType`
`payment`, `parentId`, the file in a part named `file`). The simulator (boondmanager-mock 0.15.0) replays them; the
first real write must be made on a test purchase (procedure).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..errors import BackendError
from ..purchases import NewPurchase, PaymentRecord, PaymentWrite, PurchaseRecord, Words
from .boond_client import BoondClient

#: The dictionary is the tenant's, read once an hour at most.
DICTIONARY_TTL_S = 3600.0


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _number(value: Any) -> str | None:
    """A number of the API as text (`2000.0` is `2000.0`, kept exact by `Decimal(str(...))` later)."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return repr(value) if isinstance(value, float) else str(value)
    text = str(value).strip()
    return text or None


def _relation(item: dict[str, Any], name: str) -> str | None:
    data = (((item.get("relationships") or {}).get(name)) or {}).get("data")
    if isinstance(data, dict) and data.get("id") not in (None, "", 0, "0"):
        return str(data["id"])
    return None


def _included(body: dict[str, Any], kind: str, identifier: str | None) -> dict[str, Any] | None:
    if identifier is None:
        return None
    for item in body.get("included") or []:
        if isinstance(item, dict) and item.get("type") == kind and str(item.get("id")) == identifier:
            return item
    return None


def purchase_record(item: dict[str, Any], body: dict[str, Any] | None = None) -> PurchaseRecord:
    attributes = item.get("attributes") or {}
    agency = _relation(item, "agency")
    agency_row = _included(body or {}, "agency", agency)
    return PurchaseRecord(
        id=str(item.get("id")),
        title=str(attributes.get("title") or ""),
        reference=_text(attributes.get("reference")),
        type_id=_number(attributes.get("typeOf")),
        state_id=_number(attributes.get("state")),
        agency_id=agency,
        agency_name=_text(((agency_row or {}).get("attributes") or {}).get("name")),
        company_id=_relation(item, "company"),
        contact_id=_relation(item, "contact"),
        main_manager_id=_relation(item, "mainManager"),
        date=_text(attributes.get("date")),
        start_date=_text(attributes.get("startDate")),
        end_date=_text(attributes.get("endDate")),
        forecast_excl_tax=_number(attributes.get("amountExcludingTax")),
        tax_rate=_number(attributes.get("taxRate")),
        subscription=_number(attributes.get("subscription")),
        payment_method=_number(attributes.get("paymentMethod")),
        quantity=_number(attributes.get("quantity")),
    )


def payment_record(item: dict[str, Any]) -> PaymentRecord:
    attributes = item.get("attributes") or {}
    files = (((item.get("relationships") or {}).get("files")) or {}).get("data")
    if isinstance(files, list):
        count = len(files)
    else:
        try:
            count = int(attributes.get("numberOfFiles") or 0)
        except (TypeError, ValueError):
            count = 0
    comments = attributes.get("informationComments") if "informationComments" in attributes else None
    return PaymentRecord(
        id=str(item.get("id")),
        date=_text(attributes.get("date")),
        start_date=_text(attributes.get("startDate")),
        end_date=_text(attributes.get("endDate")),
        state_id=_number(attributes.get("state")),
        amount_excl_tax=_number(attributes.get("amountExcludingTax")),
        amount_incl_tax=_number(attributes.get("amountIncludingTax")),
        number=attributes.get("number") if isinstance(attributes.get("number"), str) else None,
        files=count,
        comments=str(comments) if comments is not None else None,
    )


def _coded(entries: Any) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("id") is not None:
            out.append((str(entry["id"]), str(entry.get("value") or entry["id"])))
    return out


def words_of(body: dict[str, Any]) -> Words:
    setting = ((body.get("data") or {}).get("setting")) or {}
    return Words(
        payment_states=_coded((setting.get("state") or {}).get("payment")),
        purchase_states=_coded((setting.get("state") or {}).get("purchase")),
        purchase_types=_coded((setting.get("typeOf") or {}).get("purchase")),
        payment_methods=_coded(setting.get("paymentMethod")),
    )


def _created_id(body: dict[str, Any], what: str) -> str:
    data = body.get("data")
    created = data[0] if isinstance(data, list) and data else data
    if not isinstance(created, dict) or created.get("id") in (None, ""):
        raise BackendError(f"BoondManager created no {what} it could name: look in BoondManager before trying again")
    return str(created["id"])


def _ref(kind: str, identifier: str | None) -> dict[str, Any] | None:
    return {"data": {"id": identifier, "type": kind}} if identifier else None


def _int(value: str | None) -> int | None:
    return int(value) if value is not None and value.lstrip("-").isdigit() else None


def _float(value: str | None) -> float | None:
    return float(value) if value not in (None, "") else None


def _payment_attributes(write: PaymentWrite) -> dict[str, Any]:
    attributes: dict[str, Any] = {
        "state": _int(write.state_id),
        "paymentMethod": _int(write.payment_method),
        "amountExcludingTax": _float(write.amount_excl_tax),
        "amountIncludingTax": _float(write.amount_incl_tax),
        "number": write.number,
        "performedDate": write.performed_date,
        "informationComments": write.comments,
    }
    if write.tax_rates is not None:
        attributes["taxRates"] = [float(rate) for rate in write.tax_rates]
    for key, value in (
        ("date", write.date),
        ("startDate", write.start_date),
        ("endDate", write.end_date),
        ("expectedDate", write.date),
    ):
        if value is not None:
            attributes[key] = value
    return attributes


class ApiPurchases:
    """The reads and writes of `purchases/purchases@1`, over the client the other engines share."""

    name = "api"

    def __init__(self, client: BoondClient, clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self._clock = clock
        self._words: tuple[float, Words] | None = None

    async def words(self) -> Words:
        now = self._clock()
        if self._words is None or now - self._words[0] > DICTIONARY_TTL_S:
            self._words = (now, words_of(await self.client.get("/application/dictionary")))
        return self._words[1]

    async def agencies(self) -> list[tuple[str, str]]:
        rows = await self.client.walk("/agencies")
        return [
            (str(row["id"]), str((row.get("attributes") or {}).get("name") or row["id"]))
            for row in rows
            if isinstance(row, dict) and row.get("id") is not None
        ]

    async def search_purchases(self, text: str) -> list[PurchaseRecord]:
        rows = await self.client.walk("/purchases", {"keywords": text})
        return [purchase_record(row) for row in rows if isinstance(row, dict) and row.get("id") is not None]

    async def purchase(self, purchase_id: str) -> PurchaseRecord:
        body = await self.client.get(f"/purchases/{purchase_id}/information", missing_is=f"purchase {purchase_id}")
        item = body.get("data")
        if not isinstance(item, dict) or item.get("id") is None:
            raise BackendError(f"BoondManager answered no purchase for {purchase_id}")
        return purchase_record(item, body)

    async def payments(self, purchase_id: str, *, details_for: str | None) -> list[PaymentRecord]:
        rows = await self.client.walk(f"/purchases/{purchase_id}/payments", missing_is=f"purchase {purchase_id}")
        records = [payment_record(row) for row in rows if isinstance(row, dict) and row.get("id") is not None]
        out: list[PaymentRecord] = []
        for record in records:
            wanted = details_for == "*" or (details_for is not None and record.month == details_for)
            out.append(await self.payment(record.id) if wanted and record.comments is None else record)
        return out

    async def payment(self, payment_id: str) -> PaymentRecord:
        body = await self.client.get(f"/payments/{payment_id}", missing_is=f"payment {payment_id}")
        item = body.get("data")
        if not isinstance(item, dict) or item.get("id") is None:
            raise BackendError(f"BoondManager answered no payment for {payment_id}")
        return payment_record(item)

    async def create_purchase(self, new: NewPurchase) -> str:
        attributes: dict[str, Any] = {
            "title": new.title,
            "typeOf": _int(new.type_id),
            "state": _int(new.state_id),
            "subscription": _int(new.subscription),
            "date": new.start_date,
            "startDate": new.start_date,
            "endDate": new.end_date,
            "quantity": _float(new.quantity),
            "amountExcludingTax": _float(new.forecast_excl_tax),
            "taxRate": _float(new.tax_rate),
            "paymentMethod": _int(new.payment_method),
            "informationComments": new.comments,
        }
        relationships = {
            name: ref
            for name, ref in (
                ("company", _ref("company", new.company_id)),
                ("contact", _ref("contact", new.contact_id)),
                ("mainManager", _ref("resource", new.main_manager_id)),
                ("agency", _ref("agency", new.agency_id)),
            )
            if ref is not None
        }
        body = await self.client.request(
            "POST",
            "/purchases",
            json_body={
                "data": {
                    "type": "purchase",
                    "attributes": {k: v for k, v in attributes.items() if v is not None},
                    "relationships": relationships,
                }
            },
        )
        return _created_id(body, "purchase")

    async def create_payment(self, purchase_id: str, write: PaymentWrite) -> str:
        attributes = {k: v for k, v in _payment_attributes(write).items() if v is not None}
        body = await self.client.request(
            "POST",
            "/payments",
            json_body={
                "data": {
                    "type": "payment",
                    "attributes": attributes,
                    "relationships": {"purchase": {"data": {"id": purchase_id, "type": "purchase"}}},
                }
            },
        )
        return _created_id(body, "payment")

    async def update_payment(self, payment_id: str, write: PaymentWrite) -> None:
        attributes = {k: v for k, v in _payment_attributes(write).items() if v is not None}
        await self.client.request(
            "PUT",
            f"/payments/{payment_id}",
            json_body={"data": {"id": payment_id, "type": "payment", "attributes": attributes}},
            missing_is=f"payment {payment_id}",
        )

    async def attach_document(self, payment_id: str, filename: str, content: bytes) -> str | None:
        body = await self.client.request(
            "POST",
            "/documents",
            form={"parentType": "payment", "parentId": payment_id},
            files={"file": (filename, content, "application/pdf")},
        )
        data = body.get("data")
        created = data[0] if isinstance(data, list) and data else data
        if isinstance(created, dict) and created.get("id") not in (None, ""):
            return str(created["id"])
        return None
