# SPDX-License-Identifier: Apache-2.0
"""A small BoondManager in memory, behind the client's own three methods (`get`, `request`, `download`).

It serves the platform's evaluations and this server's tests: the engine runs on it unchanged. It holds a few records
of invented companies, answers what the real routes answer in shape, and carries on purpose fields this server must
never serve (a bank account, a social security number), or only once its family is opened (a cost, a birth date, a note
on a person).
"""

from __future__ import annotations

import copy
import re
from typing import Any

from ..errors import NotFound, Refused
from .registry import TYPES, by_wire

#: What the fake's own user is: `GET /application/current-user`.
OWNER = "demo@example.com"

#: The reporting routes of BoondManager's OpenAPI, and no other.
_REPORTS = re.compile(
    r"/reporting-(synthesis|companies|projects|resources|production-plans)|/planning-absences"
    r"|/apps/resource-planner/(resources|projects)/\d+|/projects/\d+/productivity|/purchases/\d+/simulation"
)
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
        "invoice": [{"id": 0, "value": "Draft"}, {"id": 1, "value": "Sent"}, {"id": 3, "value": "Paid"}],
    },
    "typeOf": {
        "subscription": [{"id": 0, "value": "Unit"}, {"id": 1, "value": "Monthly"}],
        "project": [{"id": 1, "value": "Technical assistance"}, {"id": 2, "value": "Fixed price"}],
    },
    "action": {
        "contact": [{"id": 61, "value": "Call"}, {"id": 62, "value": "Meeting"}],
        "candidate": [{"id": 13, "value": "Interview"}],
    },
    "civility": [{"id": 0, "value": "Mr"}, {"id": 1, "value": "Mrs"}],
    "evaluation": [{"id": "A", "value": "Excellent"}],
}


def _item(kind: str, item_id: int, attributes: dict[str, Any], **links: Any) -> dict[str, Any]:
    def data(to: Any) -> Any:
        if isinstance(to, list):
            return [data(one) for one in to]
        return None if to is None else {"id": str(to[1]), "type": to[0]}

    relations = {name: {"data": data(to)} for name, to in links.items()}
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
        "products": [
            _item("product", 1, {"name": "Support", "state": 1, "subscription": 1, "priceExcludingTax": 900.0},
                  agency=agency)
        ],
        "purchases": [_item("purchase", 1, {"title": "Licences", "state": 1, "amountExcludingTax": 1200.0})],
        "invoices": [
            _item(
                "invoice", 1,
                {"reference": "F-1", "state": 1, "bankDetailIban": "FR7630006000011234567890189",
                 "invoiceRecords": [
                     {"id": "1", "description": "December", "invoiceRecordType": {"reference": 1},
                      "amountExcludingTax": 700.0, "quantity": 10, "taxRates": [20]},
                 ]},
                order=("order", 1), files=[("document", 2)],
            )
        ],
        "provider-invoices": [_item("providerInvoice", 1, {"reference": "S-1", "amountExcludingTax": 1200.0})],
        "payments": [_item("payment", 1, {"number": "P-1", "state": 0}, purchase=("purchase", 1))],
        "groupments": [
            _item("groupment", 1, {"startDate": "2026-01-01", "loadDistribution": "manual", "averageDailyCost": 400.0},
                  project=("project", 1))
        ],
        "flags": [_item("flag", 1, {"name": "To check"}, mainManager=jane)],
        "attached-flags": [_item("attachedflag", 1, {}, flag=("flag", 1), dependsOn=("company", 1))],
        "business-units": [_item("businessunit", 1, {"name": "North"}, includedManagers=[jane])],
        "roles": [_item("role", 1, {"name": "Manager", "typeOf": "manager"})],
        "tasks": [_item("task", 1, {"row": 1, "state": True}, dependsOn=("company", 1))],
        "alerts": [_item("alert", 1, {"indicator": "projectsWithoutOrder", "module": "projects"})],
        "notifications": [
            _item("notification", 1, {"message": "A file came", "state": "new", "parentType": ["company"]},
                  createdBy=jane)
        ],
        "webhooks": [_item("webhook", 1, {"name": "Sync", "events": ["company.updated"]}, createdBy=jane)],
        "accounts": [
            _item("account", 1, {"firstName": "Jane", "lastName": "Roux", "login": OWNER, "level": "manager"},
                  mainManager=jane, agency=agency)
        ],
        "logs": [_item("log", 1, {"text": "company updated", "creationDate": "2026-12-01"}, createdBy=jane)],
        "times-reports": [
            _item(
                "timesreport", number,
                {"term": "2026-11", "state": state, "regularTimes": [
                    {"id": "1", "startDate": "2026-11-02", "duration": 1, "row": 1, "workUnitType": {"reference": 1},
                     "delivery": {"id": "1"}, "project": {"id": "1"}},
                ]},
                resource=("resource", person), agency=agency,
            )
            for number, person, state in ((1, 1, "waitingForValidation"), (2, 2, "waitingForValidation"),
                                          (3, 1, "validated"))
        ],
        "expenses-reports": [
            _item(
                "expensesreport", 1,
                {"term": "2026-11", "state": "waitingForValidation", "actualExpenses": [
                    {"id": "7", "startDate": "2026-11-03", "number": 1, "title": "Train", "reinvoiced": False,
                     "isKilometricExpense": False, "activityType": "production", "amountIncludingTax": 80.0,
                     "expenseType": {"reference": 2}, "file": {"id": "3_expense"}, "project": {"id": "1"}},
                ]},
                resource=jane, agency=agency,
            )
        ],
        "absences-reports": [
            _item(
                "absencesreport", 1,
                {"creationDate": "2026-11-20", "state": "waitingForValidation", "absencesPeriods": [
                    {"id": "1", "startDate": "2026-12-28", "endDate": "2026-12-31", "duration": 4,
                     "workUnitType": {"reference": 3}},
                ]},
                resource=jane, agency=agency,
            )
        ],
        "absences-accounts": [
            _item("absencesaccount", 1, {"period": "june", "year": 2026, "amountAcquired": 25, "deltaAcquiredUsed": 11},
                  resource=jane)
        ],
        "inactivities": [
            _item("inactivity", 1, {"inactivityType": "internal", "startDate": "2026-12-01", "endDate": "2026-12-11",
                                    "averageDailyContractCost": 400.0}, resource=jane)
        ],
        "validations": [
            _item("validation", 1, {"date": "2026-11-30", "state": "waitingForValidation"}, expectedValidator=jane,
                  dependsOn=("timesreport", 1))
        ],
        "contracts": [
            _item("contract", 1, {"startDate": "2024-01-01", "monthlySalary": 4000.0, "typeOf": 0,
                                  "healthcareNumber": "190017500000100"},
                  dependsOn=jane, agency=agency)
        ],
        "advantages": [
            _item("advantage", 1, {"date": "2026-11-30", "quantity": 19, "costPaid": 90.0,
                                   "advantageType": {"reference": 1, "name": "Meal vouchers", "frequency": "monthly",
                                                     "category": "fixedAmount", "participationQuota": 9.0,
                                                     "agencyQuota": 5.0, "employeeQuota": 4.0}},
                  resource=jane, agency=agency)
        ],
    }  # fmt: skip


#: What a tab of a record holds that its first one does not, by collection and tab.
_TABS: dict[tuple[str, str], dict[str, Any]] = {
    ("candidates", "technical-data"): {"skills": "Python, SQL", "languages": [{"language": "English", "level": "C1"}]},
    ("resources", "technical-data"): {"skills": "Delivery", "tools": [{"tool": "3", "level": 4}]},
    ("candidates", "administrative"): {"nationality": "French", "actualSalary": 38000.0},
    ("resources", "administrative"): {"nationality": "French", "healthCareNumber": "190017500000100"},
    ("opportunities", "simulation"): {"validateSimulation": False, "marginSimulatedExcludingTax": 9000.0},
    ("projects", "simulation"): {"productivityDisplay": "delivery"},
}
_DECIDED = {"validate": "validated", "reject": "rejected", "unvalidate": "waitingForValidation"}
_CV = b"Lou Blanc\nPython, SQL\nIBAN FR76 3000 6000 0112 3456 7890 189\n"


class FakeBoond:
    def __init__(self) -> None:
        self.data = _records()
        self.tabs: dict[tuple[str, str, str], dict[str, Any]] = {}
        #: The files: their name, media type and bytes.
        self.files: dict[str, tuple[str, str, bytes]] = {
            "1_resume": ("cv.txt", "text/plain", _CV),
            "2": ("invoice.txt", "text/plain", b"An invoice"),
        }
        self.find("candidates", "1")["relationships"]["resumes"] = {"data": [{"id": "1_resume", "type": "document"}]}
        #: Every call received, `(method, path)`, and the body of every write.
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []
        #: The query of every call.
        self.asked: list[dict[str, Any]] = []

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

    async def download(self, path: str, *, missing_is: str, most: int) -> tuple[bytes, str, str]:
        self.calls.append(("GET", path))
        held = self.files.get(path.rpartition("/")[2])
        if held is None:
            raise NotFound(f"{missing_is} does not exist")
        name, media, content = held
        return content, media, name

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        form: dict[str, str] | None = None,
        file: tuple[str, bytes, str] | None = None,
        missing_is: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, path))
        self.asked.append(params or {})
        if json_body is not None:
            self.bodies.append(json_body)
        try:
            return copy.deepcopy(self._answered(method, path, params or {}, json_body or {}, form, file))
        except NotFound:
            if missing_is:
                raise NotFound(f"{missing_is} does not exist") from None
            raise

    def _answered(
        self,
        method: str,
        path: str,
        params: dict[str, Any],
        body: dict[str, Any],
        form: dict[str, str] | None,
        file: tuple[str, bytes, str] | None,
    ) -> dict[str, Any]:
        if path == "/application/dictionary":
            return {"data": {"setting": _DICTIONARY}}
        if path == "/application/current-user":
            attributes = {"login": OWNER, "email1": OWNER, "firstName": "Jane", "lastName": "Roux", "level": "manager"}
            return {"data": {"id": "1", "type": "currentuser", "attributes": {**attributes, "userToken": "a-token"}}}
        if _REPORTS.fullmatch(path):
            row = _item(
                "reporting", 1, {"turnover": 7000.0, "costs": 4000.0, "canRead": True}, resource=("resource", 1)
            )
            return {"data": [row], "included": self._included([row]), "meta": {"totals": {"rows": 1}}}
        collection, _, rest = path.strip("/").partition("/")
        item_id, _, tab = rest.partition("/")
        if collection == "documents":
            return self._document(method, item_id, form, file)
        if not item_id:
            if method == "POST":
                return self._create(collection, body)
            if method == "DELETE":  # a flag is taken off by what it is on
                self._take_off(params)
                return {}
            return self._search(collection, params)
        item = self.find(collection, item_id)
        if tab == "rights":
            tabs = {"information": {"read": True, "write": True}, "administrative": {"read": True, "write": False}}
            return {"data": {"attributes": {"actions": {"share": True, "delete": False}, "apis": tabs}}}
        if tab in _DECIDED and method == "POST":
            item["attributes"]["state"] = _DECIDED[tab]
            return {}
        if (collection, tab) in _TABS:
            item = self._tab(collection, item_id, tab)
        elif tab not in ("", "information"):
            return self._listed(collection, item_id, tab)
        if method == "DELETE":
            self.data[collection].remove(item)
        elif method == "PUT":
            self._merge(item, body)
        answer = self._answer(item)
        if tab == "administrative":
            answer["included"] += [c for c in self.data["contracts"] if self._points(c, "resource", item_id)]
        return answer

    def _tab(self, collection: str, item_id: str, tab: str) -> dict[str, Any]:
        kind = next(entry.wire for entry in TYPES.values() if entry.path == collection)
        made = _item(kind, int(item_id), copy.deepcopy(_TABS[(collection, tab)]))
        return self.tabs.setdefault((collection, item_id, tab), made)

    def _listed(self, collection: str, item_id: str, tab: str) -> dict[str, Any]:
        kind = next(entry.wire for entry in TYPES.values() if entry.path == collection)
        sources = {"deliveries-groupments": ("deliveries", "groupments")}
        sources["deliveries-inactivities"] = ("deliveries", "inactivities")
        rows = [r for name in sources.get(tab, (tab,)) for r in self.data[name] if self._points(r, kind, item_id)]
        return {"data": rows, "included": self._included(rows), "meta": {"totals": {"rows": len(rows)}}}

    def _take_off(self, params: dict[str, Any]) -> None:
        on = {kind: str(item_id) for kind, item_id in params.items() if kind != "flag"}
        self.data["attached-flags"] = [
            row
            for row in self.data["attached-flags"]
            if not (
                self._points(row, "flag", params["flag"]) and any(self._points(row, kind, i) for kind, i in on.items())
            )
        ]

    def _document(
        self, method: str, item_id: str, form: dict[str, str] | None, file: tuple[str, bytes, str] | None
    ) -> dict[str, Any]:
        if method == "DELETE":
            if self.files.pop(item_id, None) is None:
                raise NotFound(f"document {item_id} does not exist")
            for items in self.data.values():
                for item in items:
                    for relation in item["relationships"].values():
                        if isinstance(relation["data"], list):
                            relation["data"] = [one for one in relation["data"] if one["id"] != item_id]
            return {}
        assert form is not None and file is not None
        entry = next(entry for entry in TYPES.values() if entry.document_parent == form["parentType"])
        parent = self.find(entry.path, form["parentId"])
        name, content, media = file
        found = str(max(int(key.partition("_")[0]) for key in self.files) + 1)
        self.files[found] = (name, media, content)
        parent["relationships"].setdefault("files", {"data": []})["data"].append({"id": found, "type": "document"})
        return {"data": {"id": found, "type": "document", "attributes": {"name": name}}}

    @staticmethod
    def _points(item: dict[str, Any], kind: str, item_id: str) -> bool:
        wanted = {"id": item_id, "type": kind}
        return any(relation["data"] == wanted for relation in item["relationships"].values())

    def _answer(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"data": item, "included": self._included([item])}

    def _included(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        wanted = {
            (one["type"], one["id"])
            for item in items
            for relation in item["relationships"].values()
            for one in (relation["data"] if isinstance(relation["data"], list) else [relation["data"]])
            if one
        }
        out: list[dict[str, Any]] = []
        for kind, item_id in sorted(wanted):
            if kind == "document":
                if held := self.files.get(item_id):
                    out.append({"id": item_id, "type": kind, "attributes": {"name": held[0]}})
                continue
            entry = by_wire(kind)
            assert entry is not None, kind
            out.extend(i for i in self.data.get(entry.path, []) if i["id"] == item_id)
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
        for name, value in (data.get("attributes") or {}).items():
            if isinstance(value, list) and any(isinstance(row, dict) for row in value):  # each line gets its id
                last = max((int(row["id"]) for row in value if row.get("id")), default=0)
                files = {row.get("id"): row["file"] for row in item["attributes"].get(name) or [] if row.get("file")}
                value = [{"id": str(last + n), **row} for n, row in enumerate(value, 1)]
                # the documented body of a line has no file: a line that keeps its id keeps its own
                value = [{**row, "file": files[row["id"]]} if row["id"] in files else row for row in value]
            item["attributes"][name] = copy.deepcopy(value)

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
        for name, attribute in ((entry.state_filter, "state"), (entry.type_filter, entry.type_field)):
            if codes := params.get(f"{name}[]"):
                rows = [r for r in rows if r["attributes"].get(attribute) in codes]
        for name, link in (("perimeterManagers[]", "mainManager"), ("perimeterAgencies[]", "agency")):
            if ids := params.get(name):
                rows = [r for r in rows if ((r["relationships"].get(link) or {}).get("data") or {}).get("id") in ids]
        if first := params.get("startMonth"):
            rows = [r for r in rows if first <= str(r["attributes"].get("term") or first) <= params["endMonth"]]
        size, page = int(params.get("maxResults", 30)), int(params.get("page", 1))
        if not entry.paged:
            size, page = max(len(rows), 1), 1
        shown = rows[(page - 1) * size : page * size]
        return {
            "data": shown,
            "included": self._included(shown),
            "meta": {"totals": {"rows": len(rows)}},
        }
