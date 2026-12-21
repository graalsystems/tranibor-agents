# SPDX-License-Identifier: Apache-2.0
"""`purchases/purchases@1` on the `api` engine, against a stand-in of BoondManager's purchase and payment routes.

The stand-in (`Purchases`) serves the routes with the shapes READ on a production tenant (`GET /purchases/{id}/
information`, `GET /purchases/{id}/payments`, `GET /payments/{id}`, `/application/dictionary`, `/agencies`) and the
write routes as the vendor's list names them and a third-party client sends them (`POST /purchases`, `POST /payments`,
`PUT /payments/{id}`, `POST /documents` multipart). The bodies it accepts are what this server assumes; nobody has run
them against a real tenant. These tests prove what the server SENDS and how it reads the answers, not BoondManager.
"""

from __future__ import annotations

import email.parser
import email.policy
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest

from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.engines.api import build_api_backends
from tranibor_boondmanager.engines.base import Composite
from tranibor_boondmanager.engines.purchases_api import ApiPurchases
from tranibor_boondmanager.errors import BackendError, NotFound
from tranibor_boondmanager.pdf import text_of
from tranibor_boondmanager.tools import TimeBillingTools

from .profile_schema import validate_output

BASE = "https://boond.example/api"
DICTIONARY = {
    "data": {
        "setting": {
            "state": {
                "payment": [
                    {"id": 0, "value": "0 - Prévisionnel"},
                    {"id": 3, "value": "01 - Programmé (A venir)"},
                    {"id": 1, "value": "02 - Confirmé - Virement à faire"},
                    {"id": 6, "value": "03 - Confirmé - Virement fait"},
                    {"id": 4, "value": "03 - Prélèvement à venir"},
                    {"id": 5, "value": "04 - Payé - Facture à récupérer"},
                    {"id": 2, "value": "05 - Payé - Dossier complet"},
                ],
                "purchase": [{"id": 1, "value": "Validé"}],
            },
            "typeOf": {"purchase": [{"id": 41, "value": "DIRECTION : Frais"}]},
            "paymentMethod": [{"id": 1, "value": "Virement"}, {"id": 3, "value": "CB"}],
        }
    }
}


def _error(status: int, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"errors": [{"status": str(status), "detail": detail}]})


def _purchase(identifier: str, title: str, year: int) -> dict[str, Any]:
    return {
        "id": identifier,
        "type": "purchase",
        "attributes": {
            "title": title, "reference": f"ACH{identifier}", "typeOf": 41, "subscription": 1, "state": 1,
            "date": f"{year}-01-01", "startDate": f"{year}-01-01", "endDate": f"{year}-12-31", "quantity": 12.0,
            "amountExcludingTax": 2000.0, "taxRate": 20.0, "paymentMethod": 3, "informationComments": "",
        },
        "relationships": {
            "agency": {"data": {"id": "1", "type": "agency"}},
            "company": {"data": {"id": "77", "type": "company"}},
            "contact": {"data": {"id": "78", "type": "contact"}},
            "mainManager": {"data": {"id": "12", "type": "resource"}},
        },
    }  # fmt: skip


class Purchases:
    """BoondManager's purchase routes, in memory. Knob: `forget_comments` (a PUT that drops informationComments)."""

    def __init__(self) -> None:
        self.purchases = {"31": _purchase("31", "CB ACME AB 2026", 2026), "32": _purchase("32", "Rent 2026", 2026)}
        self.payments: dict[str, dict[str, Any]] = {}
        self.of: dict[str, str] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.sent: list[tuple[str, str, Any]] = []
        self.forget_comments = False
        self._next = 900
        for purchase_id in ("31",):
            self._generate(purchase_id)

    def _generate(self, purchase_id: str) -> None:
        purchase = self.purchases[purchase_id]["attributes"]
        year = int(purchase["startDate"][:4])
        for month in range(1, 13):
            self._next += 1
            last = (date(year + (month == 12), month % 12 + 1, 1).toordinal()) - 1
            pid = str(self._next)
            self.payments[pid] = {
                "id": pid,
                "type": "payment",
                "attributes": {
                    "date": f"{year}-{month:02d}-01", "startDate": f"{year}-{month:02d}-01",
                    "endDate": date.fromordinal(last).isoformat(), "state": 3, "paymentMethod": 3,
                    "taxRate": 20.0, "taxRates": [20.0], "number": "", "expectedDate": f"{year}-{month:02d}-01",
                    "forceExpectedDate": False, "performedDate": "",
                    "amountExcludingTax": purchase["amountExcludingTax"],
                    "amountIncludingTax": round(purchase["amountExcludingTax"] * 1.2, 2), "informationComments": "",
                },
                "relationships": {
                    "purchase": {"data": {"id": purchase_id, "type": "purchase"}},
                    "files": {"data": []},
                    "providerInvoice": {"data": None},
                },
            }  # fmt: skip
            self.of[pid] = purchase_id

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        parts = path.strip("/").split("/")
        is_json = request.headers.get("content-type", "").startswith("application/json")
        body = json.loads(request.content) if request.content and is_json else None
        self.sent.append((request.method, path, body if body is not None else dict(request.url.params)))
        if request.method == "GET" and parts == ["application", "dictionary"]:
            return httpx.Response(200, json=DICTIONARY)
        if request.method == "GET" and parts == ["agencies"]:
            rows = [{"id": "1", "type": "agency", "attributes": {"name": "France"}}]
            return httpx.Response(200, json={"data": rows, "meta": {"totals": {"rows": 1}}})
        if request.method == "GET" and parts == ["purchases"]:
            words = request.url.params.get("keywords", "").casefold().split()
            rows = [
                {"id": p["id"], "type": "purchase", "attributes": {"title": p["attributes"]["title"]}}
                for p in self.purchases.values()
                if all(w in p["attributes"]["title"].casefold() for w in words)
            ]
            return httpx.Response(200, json={"data": rows, "meta": {"totals": {"rows": len(rows)}}})
        if request.method == "POST" and parts == ["purchases"]:
            self._next += 100
            pid = str(self._next)
            self.purchases[pid] = {"id": pid, "type": "purchase", **body["data"]}
            if body["data"]["attributes"].get("subscription") == 1:
                self._generate(pid)
            return httpx.Response(200, json={"data": self.purchases[pid]})
        if parts[0] == "purchases" and len(parts) == 3:
            if parts[1] not in self.purchases:
                return _error(404, "HTTP 404")
            if parts[2] == "information":
                agency = {"id": "1", "type": "agency", "attributes": {"name": "France"}}
                return httpx.Response(200, json={"data": self.purchases[parts[1]], "included": [agency]})
            if parts[2] == "payments":
                rows = [
                    {"id": pid, "type": "payment", "attributes": {
                        k: v for k, v in p["attributes"].items() if k != "informationComments"
                    } | {"numberOfFiles": len(p["relationships"]["files"]["data"])}}
                    for pid, p in self.payments.items()
                    if self.of[pid] == parts[1]
                ]  # fmt: skip
                return httpx.Response(200, json={"data": rows, "meta": {"totals": {"rows": len(rows)}}})
        if request.method == "POST" and parts == ["payments"]:
            purchase = (body["data"].get("relationships") or {}).get("purchase")
            if not purchase:
                return _error(422, "1017 - Missing required attribute")
            self._next += 1
            pid = str(self._next)
            self.payments[pid] = {
                "id": pid,
                "type": "payment",
                "attributes": body["data"]["attributes"],
                "relationships": {"purchase": purchase, "files": {"data": []}},
            }
            self.of[pid] = purchase["data"]["id"]
            return httpx.Response(200, json={"data": self.payments[pid]})
        if parts[0] == "payments" and len(parts) == 2:
            payment = self.payments.get(parts[1])
            if payment is None:
                return _error(404, "HTTP 404")
            if request.method == "PUT":
                sent = dict(body["data"]["attributes"])
                if self.forget_comments:
                    sent.pop("informationComments", None)
                payment["attributes"].update(sent)
            return httpx.Response(200, json={"data": payment})
        if request.method == "POST" and parts == ["documents"]:
            return self._upload(request)
        return _error(404, f"no route {request.method} {path}")

    def _upload(self, request: httpx.Request) -> httpx.Response:
        head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
        message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(head + request.content)
        fields: dict[str, Any] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if part.get_filename():
                fields[name] = (part.get_filename(), part.get_content_type(), part.get_payload(decode=True))
            else:
                fields[name] = part.get_payload(decode=True).decode()
        if fields.get("parentType") != "payment" or fields.get("parentId") not in self.payments:
            return _error(422, "1002 - Wrong or missing attribute")
        identifier = f"{len(self.documents) + 4000}_proof"
        self.documents[identifier] = fields
        self.payments[fields["parentId"]]["relationships"]["files"]["data"].append(
            {"id": identifier, "type": "document"}
        )
        return httpx.Response(200, json={"data": {"id": identifier, "type": "document", "attributes": {}}})


@dataclass
class World:
    boond: Purchases
    tools: TimeBillingTools
    engine: ApiPurchases


@pytest.fixture
async def world() -> AsyncIterator[World]:
    boond = Purchases()
    http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(boond))
    settings = Settings(base_url=BASE, client_token="c", client_key="k", daily_call_limit=1000)  # type: ignore[arg-type]
    reader, writer, client = build_api_backends(settings, CallCounter(1000), http)
    engine = ApiPurchases(client)
    composite = Composite(reader=reader, writer=writer, provider={"provider": "BoondManager"})
    tools = TimeBillingTools(composite, None, engine)  # type: ignore[arg-type]
    tools.today = lambda: date(2027, 1, 6)  # type: ignore[method-assign]
    yield World(boond, tools, engine)
    await http.aclose()


LINE = {
    "source_id": "tx-1",
    "date": "2026-09-03",
    "label": "CB TOLL",
    "category": "Déplacements",
    "amount_excl_tax": "15.33",
    "vat_amount": "3.07",
    "amount_incl_tax": "18.40",
    "receipt": True,
}


async def test_the_settings_and_the_listing_read_the_tenants_words(world: World) -> None:
    settings = await world.tools.get_purchase_settings()
    validate_output("get_purchase_settings", settings)
    assert settings["payment_states"][-1] == {"id": "2", "label": "05 - Payé - Dossier complet"}
    assert settings["agencies"] == [{"id": "1", "label": "France"}]
    listing = await world.tools.list_card_purchases(2026, month="2026-09")
    validate_output("list_card_purchases", listing)
    (card,) = listing["purchases"]
    assert card["title"] == "CB ACME AB 2026" and card["agency"] == {"id": "1", "name": "France"}
    assert card["type"] == {"id": "41", "label": "DIRECTION : Frais"} and card["forecast_excl_tax"] == "2000.00"
    assert [(p["month"], p["amount_incl_tax"], p["state"]["id"]) for p in card["payments"]] == [
        ("2026-09", "2400.00", "3")
    ]
    # One detail read, for the asked month's payment only: the tab's rows have no comments.
    details = [path for method, path, _ in world.boond.sent if method == "GET" and path.startswith("/payments/")]
    assert details == ["/payments/909"]


async def test_the_month_is_written_with_the_ADV_teams_convention(world: World) -> None:
    answer = await world.tools.record_card_month("31", "2026-09", [LINE], action_key="k-sep")
    validate_output("record_card_month", answer)
    assert (answer["payment_id"], answer["outcome"], answer["document_id"]) == ("909", "recorded", "4000_proof")
    (put,) = [body for method, _, body in world.boond.sent if method == "PUT"]
    attributes = put["data"]["attributes"]
    assert put["data"]["id"] == "909" and put["data"]["type"] == "payment"
    assert {k: v for k, v in attributes.items() if k != "informationComments"} == {
        "state": 2,
        "paymentMethod": 3,
        "amountExcludingTax": 18.4,
        "amountIncludingTax": 18.4,
        "taxRates": [0.0],
        "number": "NA",
        "performedDate": "2027-01-06",
    }
    assert attributes["informationComments"].endswith("]") and "[tranibor-action:" in attributes["informationComments"]
    name, kind, content = world.boond.documents["4000_proof"]["file"]
    assert (name, kind) == ("CB ACME AB--2026.09-18.40 Eur.pdf", "application/pdf")
    assert text_of(content)[0] == "Relevé carte 09/2026 - CB ACME AB 2026"
    again = await world.tools.record_card_month("31", "2026-09", [LINE], action_key="k-other")
    assert again["outcome"] == "already_there"
    assert [m for m, _, _ in world.boond.sent].count("PUT") == 1


async def test_a_month_without_a_payment_is_created_on_its_purchase(world: World) -> None:
    for pid in [p for p, owner in world.boond.of.items() if owner == "31"][-1:]:
        del world.boond.payments[pid]
    answer = await world.tools.record_card_month(
        "31", "2026-12", [{**LINE, "date": "2026-12-03"}], amounts="excl_and_incl", action_key="k"
    )
    assert answer["payment_created"] is True
    (post,) = [body for method, path, body in world.boond.sent if method == "POST" and path == "/payments"]
    assert post["data"]["relationships"] == {"purchase": {"data": {"id": "31", "type": "purchase"}}}
    attributes = post["data"]["attributes"]
    assert (attributes["startDate"], attributes["endDate"], attributes["date"], attributes["expectedDate"]) == (
        "2026-12-01",
        "2026-12-31",
        "2026-12-01",
        "2026-12-01",
    )
    assert (attributes["amountExcludingTax"], attributes["amountIncludingTax"]) == (15.33, 18.4)
    assert "taxRates" not in attributes


async def test_a_purchase_is_opened_from_a_model_with_its_relationships(world: World) -> None:
    answer = await world.tools.open_card_purchase("CB ACME AB 2027", 2027, "31", action_key="k")
    validate_output("open_card_purchase", answer)
    assert answer["outcome"] == "created" and len(answer["payments"]) == 12
    (post,) = [body for method, path, body in world.boond.sent if method == "POST" and path == "/purchases"]
    data = post["data"]
    assert data["type"] == "purchase"
    assert {k: v for k, v in data["attributes"].items() if k != "informationComments"} == {
        "title": "CB ACME AB 2027",
        "typeOf": 41,
        "state": 1,
        "subscription": 1,
        "date": "2027-01-01",
        "startDate": "2027-01-01",
        "endDate": "2027-12-31",
        "quantity": 12.0,
        "amountExcludingTax": 2000.0,
        "taxRate": 20.0,
        "paymentMethod": 3,
    }
    assert data["relationships"] == {
        "company": {"data": {"id": "77", "type": "company"}},
        "contact": {"data": {"id": "78", "type": "contact"}},
        "mainManager": {"data": {"id": "12", "type": "resource"}},
        "agency": {"data": {"id": "1", "type": "agency"}},
    }
    again = await world.tools.open_card_purchase("CB ACME AB 2027", 2027, "31", action_key="k2")
    assert again["outcome"] == "already_there" and again["purchase_id"] == answer["purchase_id"]


async def test_a_put_that_loses_the_comments_is_a_backend_error_and_nothing_is_attached(world: World) -> None:
    world.boond.forget_comments = True
    with pytest.raises(BackendError, match="does not hold this action's marker"):
        await world.tools.record_card_month("31", "2026-09", [LINE], action_key="k")
    assert world.boond.documents == {}


async def test_an_unknown_purchase_is_not_found(world: World) -> None:
    with pytest.raises(NotFound):
        await world.tools.record_card_month("99", "2026-09", [LINE], action_key="k")
    with pytest.raises(NotFound):
        await world.engine.payment("12345")
