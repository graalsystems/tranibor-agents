# SPDX-License-Identifier: Apache-2.0
"""A small BoondManager in memory, behind the client's own two methods (`get`, `request`).

It serves the platform's evaluations and this server's tests: the engine runs on it unchanged. It holds a few records
of invented companies, answers what the real routes answer in shape, and carries on purpose fields this server must
never serve (a cost, a birth date, a note on a person).
"""

from __future__ import annotations

import copy
import re
from typing import Any

from .errors import NotFound, Refused
from .registry import TYPES, by_wire

#: What the fake's own user is: `GET /application/current-user`.
OWNER = "demo@example.com"

_REFERENCE = re.compile(r"([A-Z]+)(\d+)")
_DICTIONARY: dict[str, Any] = {
    "state": {
        "company": [{"id": 0, "value": "Prospect"}, {"id": 1, "value": "Client"}, {"id": 2, "value": "Archived"}],
        "contact": [{"id": 0, "value": "Prospect"}, {"id": 1, "value": "Client"}],
        "opportunity": [{"id": 0, "value": "Open"}, {"id": 1, "value": "Won"}, {"id": 2, "value": "Lost"}],
        "project": [{"id": 0, "value": "Closed"}, {"id": 1, "value": "Running"}],
        "order": [{"id": 0, "value": "Archived"}, {"id": 1, "value": "Current"}],
        "resource": [{"id": 1, "value": "Active"}, {"id": 5, "value": "Leaving"}],
        "candidate": [{"id": 0, "value": "To call"}, {"id": 1, "value": "Met"}],
    },
    "typeOf": {"project": [{"id": 1, "value": "Technical assistance"}, {"id": 2, "value": "Fixed price"}]},
    "action": {
        "contact": [{"id": 61, "value": "Call"}, {"id": 62, "value": "Meeting"}],
        "candidate": [{"id": 13, "value": "Interview"}],
    },
    "civility": [{"id": 0, "value": "Mr"}, {"id": 1, "value": "Mrs"}],
    "evaluation": [{"id": "A", "value": "Excellent"}],
}


def _item(kind: str, item_id: int, attributes: dict[str, Any], **links: Any) -> dict[str, Any]:
    relations = {
        name: {"data": None if to is None else {"id": str(to[1]), "type": to[0]}} for name, to in links.items()
    }
    return {"id": str(item_id), "type": kind, "attributes": attributes, "relationships": relations}


def _records() -> dict[str, list[dict[str, Any]]]:
    jane, agency = ("resource", 1), ("agency", 1)
    return {
        "agencies": [_item("agency", 1, {"name": "Head office", "state": True, "chargeFactor": 1.5})],
        "poles": [_item("pole", 1, {"name": "Data", "state": True})],
        "resources": [
            _item(
                "resource", number,
                {"firstName": first, "lastName": last, "state": 1, "typeOf": 0,
                 "email1": f"{first.lower()}@example.com", "function": "Manager",
                 "dateOfBirth": "1990-01-01", "informationComments": "a note on a person"},
                agency=agency, mainManager=None,
            )
            for number, first, last in ((1, "Jane", "Roux"), (2, "Omar", "Petit"))
        ],
        "companies": [
            _item(
                "company", number,
                {"name": name, "state": state, "town": town, "vatNumber": "", "staff": 120, "informationComments": ""},
                mainManager=jane, agency=agency,
            )
            for number, name, state, town in (
                (1, "Northwind", 1, "Paris"), (2, "Contoso", 0, ""), (3, "Fabrikam", 0, "Lille")
            )
        ],
        "contacts": [
            _item(
                "contact", 1, {"firstName": "Ada", "lastName": "Martin", "state": 1, "email1": "ada@northwind.example"},
                company=("company", 1), mainManager=jane, agency=agency,
            )
        ],
        "opportunities": [
            _item(
                "opportunity", 1, {"title": "Data platform", "state": 0, "typeOf": 1, "startDate": "immediate"},
                company=("company", 1), contact=("contact", 1), mainManager=jane, agency=agency,
            )
        ],
        "projects": [
            _item(
                "project", 1,
                {"reference": "PRJ-1", "state": 1, "typeOf": 1, "startDate": "2026-01-01",
                 "marginSimulatedExcludingTax": 9000.0},
                company=("company", 1), mainManager=jane, agency=agency,
            )
        ],
        "orders": [
            _item("order", 1, {"number": "PO-1", "state": 1, "turnoverOrderedExcludingTax": 50000.0},
                  project=("project", 1), mainManager=jane)
        ],
        "deliveries": [
            _item("delivery", 1, {"title": "Jane at Northwind", "state": 1, "averageDailyPriceExcludingTax": 700.0,
                                  "averageDailyContractCost": 400.0},
                  project=("project", 1), dependsOn=("resource", 1))
        ],
        "positionings": [
            _item("positioning", 1, {"state": 0, "averageDailyCost": 400.0}, opportunity=("opportunity", 1),
                  dependsOn=("resource", 1))
        ],
        "actions": [
            _item("action", 1, {"typeOf": 61, "text": "First call", "startDate": "2026-12-01T10:00:00+0100"},
                  dependsOn=("contact", 1), company=("company", 1), mainManager=jane),
            _item("action", 2, {"typeOf": 13, "text": "a personnel note", "startDate": "2026-12-02T10:00:00+0100"},
                  dependsOn=("candidate", 1), company=("company", 1), mainManager=jane),
        ],
        "candidates": [
            _item("candidate", 1, {"firstName": "Lou", "lastName": "Blanc", "state": 0, "desiredSalary": 1},
                  mainManager=jane, agency=agency)
        ],
        "products": [_item("product", 1, {"name": "Support", "state": 1, "priceExcludingTax": 900.0}, agency=agency)],
        "purchases": [_item("purchase", 1, {"title": "Licences", "state": 1, "amountExcludingTax": 1200.0})],
        "invoices": [
            _item("invoice", 1, {"reference": "F-1", "state": 1, "bankDetailIban": "FR7630006000011234567890189"},
                  order=("order", 1))
        ],
        "provider-invoices": [_item("providerInvoice", 1, {"reference": "S-1", "amountExcludingTax": 1200.0})],
        "payments": [_item("payment", 1, {"number": "P-1", "state": 0}, purchase=("purchase", 1))],
    }  # fmt: skip


class FakeBoond:
    def __init__(self) -> None:
        self.data = _records()
        #: Every call received, `(method, path)`, and the body of every write.
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []

    async def aclose(self) -> None:
        return None

    def require_member(self) -> None:
        """The fake answers a call made for no one, as an evaluation is."""

    def find(self, path: str, item_id: str) -> dict[str, Any]:
        for item in self.data.get(path, []):
            if item["id"] == item_id:
                return item
        raise NotFound(f"{path} {item_id} does not exist")

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, missing_is: str | None = None
    ) -> dict[str, Any]:
        return await self.request("GET", path, params=params, missing_is=missing_is)

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        missing_is: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, path))
        if json_body is not None:
            self.bodies.append(json_body)
        if path == "/application/dictionary":
            return {"data": {"setting": copy.deepcopy(_DICTIONARY)}}
        if path == "/application/current-user":
            return {"data": {"attributes": {"login": OWNER, "email1": OWNER}}}
        collection, _, rest = path.strip("/").partition("/")
        item_id, _, tab = rest.partition("/")
        try:
            if not item_id:
                return (
                    self._create(collection, json_body or {})
                    if method == "POST"
                    else self._search(collection, params or {})
                )
            if tab == "deliveries-groupments":
                self.find(collection, item_id)
                rows = [d for d in self.data["deliveries"] if self._points(d, "project", item_id)]
                return {"data": copy.deepcopy(rows)}
            item = self.find(collection, item_id)
        except NotFound:
            if missing_is:
                raise NotFound(f"{missing_is} does not exist") from None
            raise
        if method == "DELETE":
            self.data[collection].remove(item)
        elif method == "PUT":
            self._merge(item, json_body or {})
        return self._answer(item)

    @staticmethod
    def _points(item: dict[str, Any], kind: str, item_id: str) -> bool:
        return any(relation["data"] == {"id": item_id, "type": kind} for relation in item["relationships"].values())

    def _answer(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"data": copy.deepcopy(item), "included": self._included([item])}

    def _included(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        wanted = {
            (relation["data"]["type"], relation["data"]["id"])
            for item in items
            for relation in item["relationships"].values()
            if relation["data"]
        }
        out: list[dict[str, Any]] = []
        for kind, item_id in sorted(wanted):
            entry = by_wire(kind)
            assert entry is not None
            out.extend(copy.deepcopy(i) for i in self.data.get(entry.path, []) if i["id"] == item_id)
        return out

    def _merge(self, item: dict[str, Any], body: dict[str, Any]) -> None:
        data = body.get("data") or {}
        for name, relation in (data.get("relationships") or {}).items():
            target = relation["data"]
            if target is not None:
                entry = by_wire(target["type"])
                assert entry is not None
                try:
                    self.find(entry.path, target["id"])
                except NotFound:
                    raise Refused(f"BoondManager refused: 1017 - Wrong or missing attribute ({name})") from None
            item["relationships"][name] = {"data": target}
        item["attributes"].update(data.get("attributes") or {})

    def _create(self, collection: str, body: dict[str, Any]) -> dict[str, Any]:
        items = self.data[collection]
        kind = next(entry.wire for entry in TYPES.values() if entry.path == collection)
        item = _item(kind, max((int(i["id"]) for i in items), default=0) + 1, {})
        self._merge(item, body)
        items.append(item)
        return self._answer(item)

    def _search(self, collection: str, params: dict[str, Any]) -> dict[str, Any]:
        entry = next(entry for entry in TYPES.values() if entry.path == collection)
        rows = self.data[collection]
        prefixes = {e.reference: e for e in TYPES.values() if e.reference}
        for word in str(params.get("keywords") or "").split():
            match = _REFERENCE.fullmatch(word)
            if match and match.group(1) in prefixes:
                kind, item_id = prefixes[match.group(1)], match.group(2)
                rows = [r for r in rows if self._points(r, kind.wire, item_id)]
            else:
                rows = [r for r in rows if word.casefold() in str(r["attributes"]).casefold()]
        for name, attribute in ((entry.state_filter, "state"), (entry.type_filter, "typeOf")):
            if codes := params.get(f"{name}[]"):
                rows = [r for r in rows if r["attributes"].get(attribute) in codes]
        for name, link in (("perimeterManagers[]", "mainManager"), ("perimeterAgencies[]", "agency")):
            if ids := params.get(name):
                rows = [r for r in rows if ((r["relationships"].get(link) or {}).get("data") or {}).get("id") in ids]
        size, page = int(params.get("maxResults", 30)), int(params.get("page", 1))
        shown = rows[(page - 1) * size : page * size]
        return {
            "data": copy.deepcopy(shown),
            "included": self._included(shown),
            "meta": {"totals": {"rows": len(rows)}},
        }
