# SPDX-License-Identifier: Apache-2.0
"""The `api` engine: the profile served from BoondManager's REST API, and the writes (always the API).

Reads are narrowed by BoondManager where a filter was MEASURED to work (2026-12-18, on a production tenant): the
months of `/times-reports`, the `period=inProgress` window of `/times` and its twin on `/expenses` and `/absences`,
and, on `/projects`, `/orders` and `/invoices`, a reference in `keywords` (`CSOC<company>`, `PRJ<project>`,
`BDC<order>`; an invoice belongs to its order's project and company too; references are ANDed) and `states[]`.
An `*Id` parameter would be ignored and answer the whole table, and a state code the tenant does not declare is
ignored the same way: so every filter is applied here AGAIN on what comes back, and a filter BoondManager drops
only costs calls, never a wrong answer. The related rows a mapping needs (people, companies, projects, orders) are
fetched once per tool call and dropped with it, by id when they are few and by a walk when they are many: nothing is
cached across calls, so an answer is never staler than its call. Every HTTP request goes through the shared
`CallCounter`.

What BoondManager cannot say honestly answers `not_supported`: the deliveries (missions, not delivery notes),
the projects of a person.

The two HR reads that have no collection (`list_pay_variables`, `list_movements`) cost one call per person:
`GET /resources/{id}/advantages` and `GET /resources/{id}/administrative` (measured in production; the bulk
`/advantages` is a 403 and `GET /contracts` a 405). A scan is held for `HR_SNAPSHOT_TTL` seconds, so the pages of
one listing do not each spend it again, and no longer: an answer is never staler than that. It is held for the member
whose token read it, and for no other. A scan of everyone that would take more than a quarter of the day's limit is
`not_supported`, after the one call that counts the people.
"""

from __future__ import annotations

import calendar
import contextlib
import hashlib
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import httpx

from .. import hr, mapping
from ..config import Settings
from ..counter import CallCounter
from ..errors import BackendError, Conflict, Forbidden, NotFound, NotSupported
from ..member import current_token
from ..profile import Page, money, number, overlaps, paginate
from ..rows import normalise_item
from .base import NewInvoice
from .boond_client import BoondClient

Row = dict[str, Any]

_ENTITY = {"resources": "person", "companies": "company", "projects": "project", "orders": "order"}

#: The related rows that only bring a NAME to an answer (a manager, a client), whose id is on the row itself. The other
#: two (an order, a project) decide which client and project a record belongs to: they are never guessed missing.
_LABELS = frozenset({"resources", "companies"})

#: Up to this many related rows of one kind are read by id (one call each); past it the collection is walked.
BY_ID_MAX = 4

#: The prefix of a reference in `keywords`, per related record (measured: an unknown `*Id` parameter is ignored).
_REFERENCE = {"company": "CSOC", "project": "PRJ", "order": "BDC"}


def _narrowed(states: list[int] | None = None, **records: str | None) -> dict[str, Any]:
    """BoondManager's own filters: the references in `keywords`, ANDed, and `states[]`."""
    refs = [f"{_REFERENCE[kind]}{value}" for kind, value in records.items() if value is not None]
    params: dict[str, Any] = {"keywords": " ".join(refs)} if refs else {}
    if states:
        params["states[]"] = states
    return params


#: How long the per-person scan of an HR read is kept (seconds): long enough to page through it, fresh enough.
HR_SNAPSHOT_TTL = 60.0
#: One listing that costs a call per person may take at most this share of the day's limit.
SCAN_SHARE = 4


def _today() -> date:
    return datetime.now(UTC).date()


def _month_bounds(month: str) -> tuple[str, str]:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{month}-01", f"{month}-{calendar.monthrange(year, mon)[1]:02d}"


def _rows(items: list[dict[str, Any]]) -> list[Row]:
    return [normalise_item(item) for item in items]


def _id_key(row: Row) -> tuple[int, str]:
    text = str(row["id"])
    return (int(text), text) if text.isdigit() else (0, text)


class _Lookups:
    """The related rows of ONE tool call: walked once (a listing) or fetched by id (a detail), then dropped.

    A member sees what their BoondManager rights show them, so a project they may read can have a manager they may
    not. That label is then absent (the id stays); the record is still the answer. A label missing from a collection
    already walked is not asked for again: it is out of the member's sight, and one call per hidden person would
    spend the day's limit on one listing. A hidden order or project is an error, as before: read as "none", it would
    drop an invoice from its client's list without a word."""

    def __init__(self, client: BoondClient) -> None:
        self.client = client
        self._rows: dict[str, dict[str, Row | None]] = {}
        self._walked: set[str] = set()

    async def walk(self, kind: str) -> dict[str, Row | None]:
        if kind not in self._walked:
            self._walked.add(kind)
            table = self._rows.setdefault(kind, {})
            for row in _rows(await self.client.walk(f"/{kind}")):
                table[str(row["id"])] = row
        return self._rows[kind]

    async def need(self, kind: str, identifiers: Any) -> None:
        """Have the rows of these ids at hand: by id when they are few, by a walk when they are many."""
        if kind in self._walked:
            return
        table = self._rows.setdefault(kind, {})
        wanted = {str(i) for i in identifiers if i is not None} - set(table)
        if len(wanted) > BY_ID_MAX:
            await self.walk(kind)
            return
        for identifier in sorted(wanted):
            await self.one(kind, identifier)

    async def one(self, kind: str, identifier: Any) -> Row | None:
        if identifier is None:
            return None
        table = self._rows.setdefault(kind, {})
        key = str(identifier)
        if key not in table:
            if kind in _LABELS and kind in self._walked:
                return None
            try:
                body = await self.client.get(f"/{kind}/{key}", missing_is=_ENTITY[kind])
                table[key] = normalise_item(body.get("data") or {})
            except NotFound:
                table[key] = None
            except Forbidden:
                if kind not in _LABELS:
                    raise
                table[key] = None
        return table[key]

    def peek(self, kind: str, identifier: Any) -> Row | None:
        return self._rows.get(kind, {}).get(str(identifier)) if identifier is not None else None


class ApiReader:
    name = "api"

    def __init__(self, client: BoondClient, settings: Settings, clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.inactive = settings.inactive_resource_states
        self.pay_kinds = dict(settings.pay_kinds)
        self.invoice_states = dict(settings.invoice_states)
        self.order_states = dict(settings.order_states)
        self._clock = clock
        #: By member first: what BoondManager showed one member is never served to another.
        self._held: dict[tuple[str, str, str | None], tuple[float, Any]] = {}

    # ── people ───────────────────────────────────────────────────────────────

    async def list_people(
        self, *, name: str | None, email: str | None, status: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        people = [mapping.person(r, self.inactive) for r in _rows(await self.client.walk("/resources"))]
        if name:
            people = [p for p in people if name.casefold() in p["name"].casefold()]
        if email:
            people = [p for p in people if p.get("email", "").casefold() == email.casefold()]
        people = [
            p for p in people if (status is None or p["status"] == status) and (kind is None or p["kind"] == kind)
        ]
        people.sort(key=lambda p: (p["name"].casefold(), p["id"]))
        return paginate(people, limit, offset)

    async def get_person(self, person_id: str) -> dict[str, Any]:
        body = await self.client.get(f"/resources/{person_id}", missing_is="person")
        return mapping.person(normalise_item(body["data"]), self.inactive)

    # ── projects ─────────────────────────────────────────────────────────────

    async def _project(self, row: Row, lk: _Lookups) -> dict[str, Any]:
        company = lk.peek("companies", row.get("company_id")) or await lk.one("companies", row.get("company_id"))
        manager = lk.peek("resources", row.get("main_manager_id")) or await lk.one(
            "resources", row.get("main_manager_id")
        )
        return mapping.project(row, company, manager, _today())

    async def list_projects(
        self,
        *,
        client_id: str | None,
        status: str | None,
        person_id: str | None,
        name: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        if person_id is not None:
            raise NotSupported(
                "list_projects: BoondManager has no project filter by person that costs fewer calls than a walk of "
                "every mission and time row; ask by `list_timesheets` for the person's month instead"
            )
        # First: a member without the right spends one call.
        rows = _rows(await self.client.walk("/projects", _narrowed(company=client_id)))
        lk = _Lookups(self.client)
        if client_id is not None:
            rows = [r for r in rows if str(r.get("company_id")) == client_id]
        await lk.need("companies", (r.get("company_id") for r in rows))
        await lk.need("resources", (r.get("main_manager_id") for r in rows))
        projects = [await self._project(r, lk) for r in rows]
        if status:
            projects = [p for p in projects if p["status"] == status]
        if name:
            projects = [p for p in projects if name.casefold() in p["name"].casefold()]
        projects.sort(key=lambda p: (p["name"].casefold(), p["id"]))
        return paginate(projects, limit, offset)

    async def get_project(self, project_id: str) -> dict[str, Any]:
        """The project's SEARCH row, by `keywords=PRJ<id>`: BoondManager's detail `/projects/{id}` has no `endDate`
        (measured 2026-12-18), so a project over since 2019 read there was `active` while its listing said `closed`.
        The detail is read only when the search has no such row, to tell "does not exist" from "hidden"."""
        found = [
            row
            for row in _rows(await self.client.walk("/projects", _narrowed(project=project_id)))
            if str(row["id"]) == project_id
        ]
        if found:
            row = found[0]
        else:
            body = await self.client.get(f"/projects/{project_id}", missing_is="project")
            row = normalise_item(body["data"])
        return await self._project(row, _Lookups(self.client))

    # ── orders ───────────────────────────────────────────────────────────────

    async def list_orders(
        self,
        *,
        project_id: str | None,
        client_id: str | None,
        status: str | None,
        with_remaining_only: bool,
        customer_po_reference: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        codes = None
        if status is not None:
            codes = mapping.codes_of(self.order_states, status)
            if not codes:  # no code of this tenant means it: nothing to ask BoondManager
                return paginate([], limit, offset)
        params = _narrowed(codes, company=client_id, project=project_id)
        rows = sorted(_rows(await self.client.walk("/orders", params)), key=_id_key)  # first: see `list_projects`
        if project_id is not None:
            rows = [r for r in rows if str(r.get("project_id")) == project_id]
        lk = _Lookups(self.client)
        await lk.need("projects", (r.get("project_id") for r in rows))
        projects = {str(r.get("project_id")): lk.peek("projects", r.get("project_id")) for r in rows}
        if client_id is not None:
            rows = [
                r for r in rows if str((projects.get(str(r.get("project_id"))) or {}).get("company_id")) == client_id
            ]
        await lk.need("companies", ((p or {}).get("company_id") for p in projects.values()))
        out = []
        for row in rows:
            if project_id is not None and str(row.get("project_id")) != project_id:
                continue
            if customer_po_reference is not None and str(row.get("reference")) != customer_po_reference:
                continue
            project = projects.get(str(row.get("project_id")))
            company = lk.peek("companies", (project or {}).get("company_id"))
            mapped = mapping.order(row, project, company, self.order_states)
            if status is not None and mapped["status"] != status:
                continue
            if with_remaining_only and Decimal(mapped["remaining_amount"]) <= 0:
                continue
            out.append(mapped)
        return paginate(out, limit, offset)

    async def get_order(self, order_id: str) -> dict[str, Any]:
        # BoondManager orders carry no rates in the shapes this server knows: `rates` is not served.
        body = await self.client.get(f"/orders/{order_id}", missing_is="order")
        row = normalise_item(body["data"])
        lk = _Lookups(self.client)
        project = await lk.one("projects", row.get("project_id"))
        company = await lk.one("companies", (project or {}).get("company_id"))
        return mapping.order(row, project, company, self.order_states)

    # ── timesheets ───────────────────────────────────────────────────────────

    async def _times(self, month: str) -> list[Row]:
        start, end = _month_bounds(month)
        items = await self.client.walk("/times", {"period": "inProgress", "startDate": start, "endDate": end})
        return _rows(items)

    async def list_timesheets(
        self,
        *,
        month: str,
        person_id: str | None,
        project_id: str | None,
        state: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        reports = _rows(await self.client.walk("/times-reports", {"startMonth": month, "endMonth": month}))
        reports = [r for r in reports if r.get("term") == month]
        if person_id is not None:
            reports = [r for r in reports if str(r.get("resource_id")) == person_id]
        times = await self._times(month)
        by_report: dict[str, list[Row]] = {}
        for t in times:
            by_report.setdefault(str(t.get("times_report_id")), []).append(t)
        if project_id is not None:
            reports = [
                r
                for r in reports
                if any(str(t.get("project_id")) == project_id for t in by_report.get(str(r["id"]), []))
            ]
        owners = await _Lookups(self.client).walk("resources")
        sheets = [
            mapping.timesheet(
                r, owners.get(str(r.get("resource_id"))), by_report.get(str(r["id"]), []), with_lines=False
            )
            for r in sorted(reports, key=_id_key)
        ]
        if state:
            sheets = [s for s in sheets if s["state"] == state]
        return paginate(sheets, limit, offset)

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]:
        body = await self.client.get(f"/times-reports/{timesheet_id}", missing_is="timesheet")
        row = normalise_item(body["data"])
        times = [t for t in await self._times(str(row["term"])) if str(t.get("times_report_id")) == str(row["id"])]
        owner = await _Lookups(self.client).one("resources", row.get("resource_id"))
        return mapping.timesheet(row, owner, times, with_lines=True)

    # ── deliveries ───────────────────────────────────────────────────────────

    async def list_deliveries(
        self,
        *,
        order_id: str | None,
        project_id: str | None,
        state: str | None,
        delivered_from: date | None,
        delivered_to: date | None,
        limit: int,
        offset: int,
    ) -> Page:
        raise NotSupported(
            "list_deliveries: BoondManager's deliveries are missions (a person staffed on a project), not delivery "
            "notes or acceptance reports, and `GET /deliveries` answers 405 in production; no document of that "
            "kind can be listed, and nothing was approximated"
        )

    # ── invoices ─────────────────────────────────────────────────────────────

    async def _invoice(self, row: Row, lk: _Lookups) -> dict[str, Any]:
        order = lk.peek("orders", row.get("order_id")) or await lk.one("orders", row.get("order_id"))
        project = lk.peek("projects", (order or {}).get("project_id")) or await lk.one(
            "projects", (order or {}).get("project_id")
        )
        company = lk.peek("companies", (project or {}).get("company_id")) or await lk.one(
            "companies", (project or {}).get("company_id")
        )
        return mapping.invoice(row, order, project, company, self.invoice_states)

    async def list_invoices(
        self,
        *,
        client_id: str | None,
        order_id: str | None,
        project_id: str | None,
        period: str | None,
        state: str | None,
        number: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        codes = None
        if state is not None:
            codes = mapping.codes_of(self.invoice_states, state)
            if not codes:
                return paginate([], limit, offset)
        params = _narrowed(codes, company=client_id, project=project_id, order=order_id)
        if period:
            first, last = _month_bounds(period)
            params.update({"period": "period", "startDate": first, "endDate": last})  # the RAML's own window
        rows = _rows(await self.client.walk("/invoices", params))
        if order_id is not None:
            rows = [r for r in rows if str(r.get("order_id")) == order_id]
        lk = _Lookups(self.client)
        await lk.need("orders", (r.get("order_id") for r in rows))
        orders = [lk.peek("orders", r.get("order_id")) for r in rows]
        await lk.need("projects", ((o or {}).get("project_id") for o in orders))
        projects = [lk.peek("projects", (o or {}).get("project_id")) for o in orders]
        await lk.need("companies", ((p or {}).get("company_id") for p in projects))
        mapped = [await self._invoice(r, lk) for r in sorted(rows, key=_id_key)]
        for key, value in (("client_id", client_id), ("project_id", project_id), ("period", period), ("state", state)):
            if value is not None:
                mapped = [m for m in mapped if m.get(key) == value]
        if number is not None:
            mapped = [m for m in mapped if m.get("number") == number]
        return paginate(mapped, limit, offset)

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        body = await self.client.get(f"/invoices/{invoice_id}", missing_is="invoice")
        data = body["data"]
        mapped = await self._invoice(normalise_item(data), _Lookups(self.client))
        if (lines := _lines_of(data)) is not None:
            mapped["lines"] = lines
        return mapped

    # ── absences ─────────────────────────────────────────────────────────────

    async def list_absences(
        self,
        *,
        person_id: str | None,
        email: str | None,
        start: date | None,
        end: date | None,
        kind: str | None,
        state: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        params = _window(start, end)
        owners = {str(r["id"]): r for r in _rows(await self.client.walk("/resources"))}  # the work e-mail is theirs
        out = [
            mapping.absence(r, owners.get(str(r.get("absences_report__resource__id"))))
            for r in _rows(await self.client.walk("/absences", params))
        ]
        out = [
            a
            for a in out
            if (person_id is None or a["person"]["id"] == person_id)
            and (email is None or a["person"].get("email", "").casefold() == email.casefold())
            and (kind is None or a["kind"] == kind)
            and (state is None or a["state"] == state)
            and overlaps(a["start_date"], a["end_date"], start, end)
        ]
        out.sort(key=lambda a: (a["start_date"], a["id"]))
        return paginate(out, limit, offset)

    # ── the HR reads: one call per person ────────────────────────────────────

    async def _snapshot(self, name: str, person_id: str | None, load: Callable[[], Awaitable[Any]]) -> Any:
        # Raises `NotLinked` without a token, before anything held is looked at.
        member = hashlib.sha256(current_token().encode()).hexdigest()
        key = (member, name, person_id)
        now = self._clock()
        kept = self._held.get(key)
        if kept is not None and kept[0] > now:
            return kept[1]
        value = await load()
        self._held = {k: v for k, v in self._held.items() if v[0] > now}
        self._held[key] = (now + HR_SNAPSHOT_TTL, value)
        return value

    async def _owners(self, person_id: str | None) -> list[Row]:
        """The people an HR read goes through: the one asked for (none when unknown), or every resource, refused
        when a call for each of them would take more than a quarter of the day's limit."""
        if person_id is None:
            everyone = sorted(_rows(await self.client.walk("/resources")), key=_id_key)
            counter = self.client.counter
            most = counter.limit // SCAN_SHARE
            if counter.per_person is not None and counter.per_person < most:
                most = counter.per_person  # refused now rather than half way through the scan
            if len(everyone) > most:
                raise NotSupported(
                    f"reading this for the whole company costs one BoondManager call per person, {len(everyone)} here, "
                    f"and one listing may take at most {most} (a quarter of `daily_call_limit`, or your share of it "
                    "when that is smaller); ask for one person with `person_id`"
                )
            return everyone
        try:
            body = await self.client.get(f"/resources/{person_id}", missing_is="person")
        except NotFound:
            return []
        return [normalise_item(body["data"])]

    async def list_pay_variables(
        self, *, period: str, person_id: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        async def load() -> list[tuple[Row, list[Row]]]:
            scan: list[tuple[Row, list[Row]]] = []
            for owner in await self._owners(person_id):
                # A 404 is a person without the tab: nothing paid. A 403 is the API user's right and is an ERROR, not
                # an empty answer: "nothing was paid" must never be what a missing right reads as.
                try:
                    items = await self.client.walk(f"/resources/{owner['id']}/advantages", missing_is="advantages")
                except NotFound:
                    items = []
                scan.append((owner, [hr.advantage_fields(item) for item in items]))
            return scan

        scan = await self._snapshot("pay", person_id, load)
        return paginate(hr.pay_variables(scan, period, kind, self.pay_kinds), limit, offset)

    async def list_movements(
        self, *, kind: str | None, start: date | None, end: date | None, person_id: str | None, limit: int, offset: int
    ) -> Page:
        async def load() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            for owner in await self._owners(person_id):
                try:
                    body = await self.client.get(f"/resources/{owner['id']}/administrative", missing_is="person")
                except NotFound:
                    continue
                data = body.get("data") or {}
                wanted = {
                    str(ref.get("id"))
                    for ref in ((data.get("relationships") or {}).get("contracts") or {}).get("data") or []
                }
                # The contract in `included` carries its pay in production: only its two dates are kept, here.
                spans = [
                    span
                    for item in body.get("included") or []
                    if item.get("type") == "contract"
                    and str(item.get("id")) in wanted
                    and (span := hr.contract_span(item)) is not None
                ]
                found.extend(hr.movements(owner, spans))
            return found

        every = await self._snapshot("movements", person_id, load)
        return paginate(hr.select_movements(every, kind, start, end), limit, offset)

    # ── expense lines ────────────────────────────────────────────────────────

    async def list_expense_lines(
        self,
        *,
        person_id: str | None,
        report_id: str | None,
        project_id: str | None,
        state: str | None,
        start: date | None,
        end: date | None,
        rebillable: bool | None,
        limit: int,
        offset: int,
    ) -> Page:
        rows = _rows(await self.client.walk("/expenses", _window(start, end)))
        rows = [
            r
            for r in rows
            if (person_id is None or str(r.get("expenses_report__resource__id")) == person_id)
            and (report_id is None or str(r.get("expenses_report__id")) == report_id)
            and (project_id is None or str(r.get("project__id")) == project_id)
            and (rebillable is None or bool(r.get("reinvoiced")) == rebillable)
            and (start is None or str(r.get("start_date"))[:10] >= start.isoformat())
            and (end is None or str(r.get("start_date"))[:10] <= end.isoformat())
        ]
        rows = [
            r for r in rows if state is None or mapping.REPORT_STATE.get(str(r.get("expenses_report__state"))) == state
        ]
        rows.sort(key=lambda r: (str(r.get("start_date")), _id_key(r)))
        page = paginate(rows, limit, offset)
        receipts: dict[str, bool] = {}
        items = []
        for row in page.items:
            has = row.get("has_attachment")
            if has is None:
                rid = str(row.get("expenses_report__id"))
                if rid not in receipts:
                    report = await self.client.get(f"/expenses-reports/{rid}", missing_is="expenses report")
                    files = (report.get("data") or {}).get("attributes", {}).get("files") or []
                    receipts[rid] = bool(files)  # a receipt is a file on the report: no file read means none attached
                has = receipts[rid]
            items.append(mapping.expense_line(row, has_receipt=bool(has)))
        return Page(items=items, total=page.total, limit=limit, offset=offset)

    # ── expense types (expenses/expenses@1) ──────────────────────────────────

    async def expense_types(self, person_id: str) -> list[dict[str, Any]]:
        """The expense types of the person's agency: `GET /resources/{id}` for the agency, then
        `GET /agencies/{id}/activity-expenses` (`expenseTypes`, each `{reference, name, taxRate, state}` in
        BoondManager's public OpenAPI; NOT measured on a tenant). A type whose `state` is false is left out."""
        body = await self.client.get(f"/resources/{person_id}", missing_is="person")
        agency = (((body.get("data") or {}).get("relationships") or {}).get("agency") or {}).get("data") or {}
        if agency.get("id") is None:
            raise NotSupported(f"person {person_id} has no agency in BoondManager, so no expense type is defined")
        settings = await self.client.get(f"/agencies/{agency['id']}/activity-expenses", missing_is="agency")
        types = ((settings.get("data") or {}).get("attributes") or {}).get("expenseTypes") or []
        out: list[dict[str, Any]] = []
        for kind in types:
            if not isinstance(kind, dict) or kind.get("state") is False:
                continue
            reference, name = kind.get("reference"), str(kind.get("name") or "").strip()
            if reference is None or not name:
                continue
            item: dict[str, Any] = {"id": str(reference), "name": name}
            with contextlib.suppress(InvalidOperation, ValueError):
                if kind.get("taxRate") is not None and (rate := Decimal(str(kind["taxRate"]))) >= 0:
                    item["vat_rate"] = number(rate)
            out.append(item)
        return out


def _window(start: date | None, end: date | None) -> dict[str, Any]:
    if start is None and end is None:
        return {}
    return {
        "period": "inProgress",
        "startDate": (start or date(1900, 1, 1)).isoformat(),
        "endDate": (end or date(2099, 12, 31)).isoformat(),
    }


def _lines_of(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The invoice's lines from its `invoiceRecords`, only when each one is unambiguous; else none are served."""
    records = (data.get("attributes") or {}).get("invoiceRecords")
    if not isinstance(records, list) or not records:
        return None
    lines = []
    try:
        for record in records:
            quantity = Decimal(str(record["quantity"]))
            price = Decimal(str(record["amountExcludingTax"]))
            lines.append(
                {
                    "description": str(record.get("description") or ""),
                    "quantity": number(quantity),
                    "unit_price": money(price),
                    "amount": money(quantity * price),
                }
            )
    except (KeyError, InvalidOperation):
        return None
    return lines


class ApiWriter:
    name = "api"

    def __init__(self, client: BoondClient, settings: Settings) -> None:
        self.client = client
        self.validator = settings.validator_resource_id
        self.invoice_states = dict(settings.invoice_states)
        self.order_states = dict(settings.order_states)
        self._reader = ApiReader(client, settings)

    # ── invoices ─────────────────────────────────────────────────────────────

    async def drafts_of(self, order_id: str, period: str | None) -> list[dict[str, Any]]:
        """The drafts of an order for a period, `None` meaning any draft of the order. Costs the pages of
        `/invoices` narrowed to the order's drafts by BoondManager (`BDC<order>` and `states[]`), checked again here."""
        draft = mapping.DRAFT_INVOICE_CODE
        rows = [
            r
            for r in _rows(await self.client.walk("/invoices", _narrowed([draft], order=order_id)))
            if str(r.get("order_id")) == order_id and str(r.get("state")) == str(draft)
        ]
        if period is not None:
            rows = [r for r in rows if str(r.get("start_date"))[:7] == period]
        return [await self._reader.get_invoice(str(r["id"])) for r in sorted(rows, key=_id_key)]

    async def draft_of_action(self, order_id: str, action_key: str) -> dict[str, Any] | None:
        marker = _marker(action_key)
        for draft in await self.drafts_of(order_id, None):
            try:
                body = await self.client.get(f"/invoices/{draft['id']}/information")
            except NotFound:
                continue
            comments = str(((body.get("data") or {}).get("attributes") or {}).get("informationComments") or "")
            if marker in comments.splitlines():
                return draft
        return None

    async def create_invoice_draft(self, new: NewInvoice, *, action_key: str) -> dict[str, Any]:
        body = await self.client.get(f"/orders/{new.order_id}", missing_is="order")
        state = normalise_item(body["data"]).get("state")
        status = self.order_states.get(int(str(state))) if str(state).isdigit() else None
        if status is None:
            raise NotSupported(
                f"order state code {state!r} is not one this server knows; the administrator maps it in `order_states`"
            )
        if status in ("closed", "cancelled"):
            raise Conflict(f"order_closed: order {new.order_id} is {status}")
        first, last = _month_bounds(new.period) if new.period else (_today().isoformat(),) * 2
        attributes: dict[str, Any] = {
            "date": _today().isoformat(),
            "startDate": first,
            "endDate": last,
            "invoiceRecords": [
                {
                    "invoiceRecordType": None,
                    "description": _description(line),
                    "amountExcludingTax": float(Decimal(line.unit_price)),
                    "quantity": float(Decimal(line.quantity)),
                    # The tenant's tax dictionary decides the rate; none is named here, so its default applies.
                    "taxRates": [],
                    "taxes": [],
                }
                for line in new.lines
            ],
        }
        if new.reference:
            attributes["buyerReference"] = new.reference
        created = await self.client.request(
            "POST",
            "/invoices",
            params={"method": "legacy"},
            json_body={
                "data": {
                    "type": "invoice",
                    "attributes": attributes,
                    "relationships": {"order": {"data": {"id": new.order_id, "type": "order"}}},
                }
            },
        )
        invoice_id = str(created["data"]["id"])
        comments = _marker(action_key) + (f"\n{new.note}" if new.note else "")
        try:
            await self.client.request(
                "PUT",
                f"/invoices/{invoice_id}/information",
                json_body={"data": {"type": "invoice", "attributes": {"informationComments": comments}}},
            )
        except Exception:
            # No marker, no way to find this draft again after a restart: take it back rather than leave it orphaned.
            with contextlib.suppress(Exception):  # the first failure is the answer
                await self.client.request("DELETE", f"/invoices/{invoice_id}")
            raise
        invoice = await self._reader.get_invoice(invoice_id)
        if "lines" not in invoice:
            # The detail did not echo its records: the lines are the ones this call just posted.
            invoice["lines"] = [_sent_line(line) for line in new.lines]
        return invoice

    async def discard_invoice_draft(self, invoice_id: str, reason: str | None) -> dict[str, Any]:
        body = await self.client.get(f"/invoices/{invoice_id}", missing_is="invoice")
        code = normalise_item(body["data"]).get("state")
        if str(code) != str(mapping.DRAFT_INVOICE_CODE):
            known = self.invoice_states.get(int(str(code))) if str(code).isdigit() else None
            what = f"in state code {code} ({known})" if known == "draft" else (known or f"in state code {code}")
            raise Conflict(f"not_a_draft: invoice {invoice_id} is {what}")
        await self.client.request("DELETE", f"/invoices/{invoice_id}")
        return {"invoice_id": invoice_id, "state": "cancelled", "previous_state": "draft", "discarded": True}

    # ── expense lines (decided on their report) ──────────────────────────────

    async def decide_expense_line(
        self, expense_line_id: str, target: Literal["validated", "rejected", "submitted"], comment: str | None
    ) -> dict[str, Any]:
        if self.validator is None:
            raise NotSupported(
                "this instance decides on no expense: BoondManager asks who validates, and the administrator has not "
                "set `validator_resource_id`; nothing was sent. Decide it in BoondManager, or ask them to set it"
            )
        report_id, line_id = mapping.split_expense_line_id(expense_line_id)
        if not report_id or not line_id:
            raise NotFound(
                f"expense line {expense_line_id!r}: ids are `<report>:<line>` as list_expense_lines gives them"
            )
        report = await self.client.get(f"/expenses-reports/{report_id}", missing_is="expense line")
        raw_state = str(((report.get("data") or {}).get("attributes") or {}).get("state"))
        current = mapping.REPORT_STATE.get(raw_state)
        if current is None:
            raise NotSupported(f"expenses report state {raw_state!r} is not one this server knows")
        # BoondManager decides on a whole report. The lines are read to be sure the decision touches this line only.
        lines = [
            r for r in _rows(await self.client.walk("/expenses")) if str(r.get("expenses_report__id")) == report_id
        ]
        if line_id not in {str(r["id"]) for r in lines}:
            raise NotFound(f"expense line {expense_line_id} does not exist")
        if len(lines) > 1:
            raise NotSupported(
                f"BoondManager validates, rejects and reopens a whole expenses report, and report {report_id} holds "
                f"{len(lines)} lines: a decision on one line would silently decide the others; nothing was written. "
                "Decide it in BoondManager, or split the report there"
            )
        result = {"expense_line_id": expense_line_id, "previous_state": current}

        def done(state: str, changed: bool) -> dict[str, Any]:
            return {**result, "state": state, "changed": changed}

        base = f"/expenses-reports/{report_id}"
        who = {"expectedValidator": self.validator}
        if target == "validated":
            if current == "validated":
                return done("validated", False)
            if current != "submitted":
                raise Conflict(f"not_submitted: the report is {current}")
            await self.client.request("POST", f"{base}/validate", params=who)  # the RAML has no comment field
            return done("validated", True)
        if target == "rejected":
            if current == "rejected":
                return done("rejected", False)
            if current != "submitted":
                raise Conflict(f"not_submitted: the report is {current}")
            await self.client.request(
                "POST",
                f"{base}/reject",
                params={**who, "reason": comment or "", "rejectTypeOf": "correctionForPreviousValidator"},
            )
            return done("rejected", True)
        if current == "submitted":
            return done("submitted", False)
        if current == "validated":
            await self.client.request("POST", f"{base}/unvalidate", params=who)
            return done("submitted", True)
        raise NotSupported(
            f"BoondManager has no route to reopen a {current} expenses report (only `unvalidate` of a validated one); "
            "nothing was written"
        )

    # ── expense reports (expenses/expenses@1) ────────────────────────────────
    # Everything below follows BoondManager's public OpenAPI and was NOT run against a real tenant: the routes, the
    # body of `POST /expenses-reports`, and above all that `PUT /expenses-reports/{id}` REPLACES `actualExpenses` with
    # the array it is sent (so the array is re-read just before and sent whole, each line it had echoed with its `id`),
    # the length a `title` may have, what `tax` means (an amount here) and whether a line's receipt survives the PUT
    # (the PUT schema has no `file`: the read after the write checks it). See server/PROFILE.md.

    async def _expense_report_data(self, report_id: str) -> dict[str, Any]:
        body = await self.client.get(f"/expenses-reports/{report_id}", missing_is="expenses report")
        data = body.get("data")
        if not isinstance(data, dict):
            raise BackendError(f"BoondManager answered GET /expenses-reports/{report_id} without its data")
        return data

    @staticmethod
    def _expense_report(report_id: str, data: dict[str, Any]) -> dict[str, Any]:
        attributes = data.get("attributes") or {}
        raw_state = str(attributes.get("state"))
        state = mapping.REPORT_STATE.get(raw_state)
        if state is None:
            raise NotSupported(f"expenses report state {raw_state!r} is not one this server knows")
        closed = bool(attributes.get("closed"))
        return {
            "id": report_id,
            "month": str(attributes.get("term") or "")[:7],
            "state": state,
            "closed": closed,
            "editable": raw_state == "savedAndNoValidation" and not closed,
            "lines": [
                {"id": str(item.get("id")), "title": str(item.get("title") or "")}
                for item in attributes.get("actualExpenses") or []
                if isinstance(item, dict)
            ],
        }

    async def find_expense_report(self, person_id: str, month: str) -> dict[str, Any] | None:
        """`GET /resources/{id}/expenses-reports` (the person's reports, `term` on each), walked."""
        rows = await self.client.walk(f"/resources/{person_id}/expenses-reports", missing_is="person")
        ids = sorted(
            (str(r.get("id")) for r in rows if str((r.get("attributes") or {}).get("term") or "")[:7] == month),
            key=lambda i: (int(i), i) if i.isdigit() else (0, i),
        )
        if not ids:
            return None
        return self._expense_report(ids[0], await self._expense_report_data(ids[0]))

    async def create_expense_report(self, person_id: str, month: str) -> dict[str, Any]:
        """`POST /expenses-reports` with the term and the resource. BoondManager holds one report per person and month
        (422, code 3804): when the POST fails, the report a concurrent call made is looked for before failing."""
        body = {
            "data": {
                "type": "expensesreport",
                "attributes": {"term": month},
                "relationships": {"resource": {"data": {"id": person_id, "type": "resource"}}},
            }
        }
        try:
            created = await self.client.request("POST", "/expenses-reports", json_body=body)
        except BackendError:
            if (existing := await self.find_expense_report(person_id, month)) is not None:
                return existing
            raise
        report_id = str((created.get("data") or {}).get("id") or "")
        if not report_id:
            raise BackendError("BoondManager created an expenses report and gave no id")
        return self._expense_report(report_id, await self._expense_report_data(report_id))

    async def append_expense_lines(self, report_id: str, lines: list[Any]) -> dict[str, Any]:
        data = await self._expense_report_data(report_id)  # read again just before the write
        before = self._expense_report(report_id, data)
        if not before["editable"]:
            why = "closed" if before["closed"] else before["state"]
            raise Conflict(f"report_{why}: the expenses report {report_id} is {why}; nothing was written")
        existing = [i for i in (data.get("attributes") or {}).get("actualExpenses") or [] if isinstance(i, dict)]
        titles = " ".join(str(i.get("title") or "") for i in existing)
        numbers = [i["number"] for i in existing if isinstance(i.get("number"), int)]
        sent = [_echo_expense(item) for item in existing]
        following = max(numbers, default=0)
        for line in lines:
            if f"[source:{line.source_id}]" in titles:
                continue
            following += 1
            sent.append(_new_expense(line, following))
        if len(sent) == len(existing):
            return before
        await self.client.request(
            "PUT",
            f"/expenses-reports/{report_id}",
            json_body={"data": {"type": "expensesreport", "attributes": {"actualExpenses": sent}}},
        )
        after_data = await self._expense_report_data(report_id)
        after_items = {
            str(i.get("id")): i
            for i in (after_data.get("attributes") or {}).get("actualExpenses") or []
            if isinstance(i, dict)
        }
        lost = [
            str(item.get("id"))
            for item in existing
            if str(item.get("id")) not in after_items
            or after_items[str(item.get("id"))].get("amountIncludingTax") != item.get("amountIncludingTax")
            or (item.get("file") and not after_items[str(item.get("id"))].get("file"))
        ]
        if lost:
            raise BackendError(
                f"the expenses report {report_id} read after the write no longer holds, unchanged, the line(s) "
                f"{', '.join(lost)} it had (amount or receipt): BoondManager's PUT did not keep them. Check the report "
                "in BoondManager; nothing will be written to it again until it is checked"
            )
        return self._expense_report(report_id, after_data)


#: The fields of a line `PUT /expenses-reports/{id}` takes back as they were read (public OpenAPI, "Update").
_ECHOED = (
    "startDate", "number", "title", "currency", "exchangeRate", "numberOfKilometers", "amountIncludingTax", "tax",
    "reinvoiced", "isKilometricExpense", "activityType", "guestResources", "guestResourcesManual", "guestContacts",
    "guestContactsManual", "guestCandidates", "guestCandidatesManual",
)  # fmt: skip


def _relation_id(value: Any) -> Any:
    if not isinstance(value, dict):
        return None
    if value.get("id") is not None:
        return value["id"]
    data = value.get("data")
    return data.get("id") if isinstance(data, dict) else None


def _echo_expense(item: dict[str, Any]) -> dict[str, Any]:
    """A line the report already holds, sent back as it was read: its `id`, its fields, its relations by id."""
    out: dict[str, Any] = {"id": item.get("id")}
    out.update({key: item[key] for key in _ECHOED if key in item})
    kind = item.get("expenseType")
    reference = kind.get("reference") if isinstance(kind, dict) else None
    out["expenseType"] = {"reference": reference} if reference is not None else {"data": None}
    for relation in ("delivery", "batch", "project"):
        identifier = _relation_id(item.get(relation))
        out[relation] = {"id": str(identifier)} if identifier is not None else {"data": None}
    return out


def _new_expense(line: Any, position: int) -> dict[str, Any]:
    """A new line ("Create" in the public OpenAPI): an internal expense, no project, not rebilled, no receipt."""
    out: dict[str, Any] = {
        "startDate": line.date,
        "number": position,
        "title": line.title,
        "amountIncludingTax": float(Decimal(line.amount)),
        "reinvoiced": False,
        "isKilometricExpense": False,
        "activityType": "internal",
        "expenseType": {"reference": int(line.expense_type_id)}
        if line.expense_type_id.isdigit()
        else {"reference": line.expense_type_id},
        "delivery": {"data": None},
        "batch": {"data": None},
        "project": {"data": None},
    }
    if line.vat_amount is not None:
        out["tax"] = float(Decimal(line.vat_amount))  # an amount: what BoondManager's `tax` means is not proven
    if line.currency is not None:
        out["currency"] = next(code for code, iso in mapping.CURRENCY.items() if iso == line.currency)
    return out


def _marker(action_key: str) -> str:
    return f"tranibor-action:{action_key}"


def _description(line: Any) -> str:
    links = [
        f"{label} {value}"
        for label, value in (
            ("timesheet", line.timesheet_id),
            ("delivery", line.delivery_id),
            ("expense", line.expense_line_id),
            ("person", line.person_id),
        )
        if value
    ]
    return f"{line.description} [{'; '.join(links)}]" if links else str(line.description)


def _sent_line(line: Any) -> dict[str, Any]:
    return {
        "description": _description(line),
        "quantity": line.quantity,
        "unit": line.unit,
        "unit_price": line.unit_price,
        "amount": line.amount,
    }


def build_api_backends(
    settings: Settings, counter: CallCounter, http: httpx.AsyncClient | None = None
) -> tuple[ApiReader, ApiWriter, BoondClient]:
    """The reader, the writer and the client they share (and its counter)."""
    assert settings.base_url and settings.client_token and settings.client_key
    client = BoondClient(
        settings.base_url,
        settings.client_token.get_secret_value(),
        settings.client_key.get_secret_value(),
        counter,
        http=http,
    )
    return ApiReader(client, settings), ApiWriter(client, settings), client
