# SPDX-License-Identifier: Apache-2.0
"""The `postgres` reading engine: the fourteen reads of the profile served from a mirror of BoondManager.

The mirror has the documented schema (`postgres_schema.py`, PROFILE.md "The postgres engine"). The engine never
writes (its connections are read-only) and sends nothing to BoondManager: it costs no call of the daily budget.
Rows are `rows.py` rows, so `mapping.py` answers exactly what the `api` engine answers for the same data. SQL
narrows the candidates on text, integer and equality filters that every executor serves; dates, states and names
are finished in Python, because a pipeline may have loaded a date column as `date`, `timestamptz` or text.

The mirror lags the extractor that fills it: an answer is as fresh as the last load.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from datetime import date
from typing import TYPE_CHECKING, Any, Protocol

from .. import mapping
from ..errors import BackendError, NotFound, NotSupported
from ..profile import Page, overlaps, paginate

if TYPE_CHECKING:
    from ..config import Settings

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CHUNK = 500
DELIVERIES_NOT_SUPPORTED = (
    "BoondManager's deliveries are missions (a person staffed on a project), not delivery notes or acceptance "
    "reports; the profile's list_deliveries cannot be served honestly"
)
_REPORT_STATE_OF = {v: k for k, v in mapping.REPORT_STATE.items()}
_INVOICE_STATE_OF = {v: k for k, v in mapping.INVOICE_STATE.items()}

Row = dict[str, Any]


class MirrorError(Exception):
    """An executor's failure, already stripped of anything secret."""


class MissingTable(MirrorError):
    pass


class Unreachable(MirrorError):
    pass


class Executor(Protocol):
    async def fetch(self, sql: str, args: Sequence[Any]) -> list[Row]: ...

    async def columns(self, schema: str, table: str) -> set[str]: ...

    async def aclose(self) -> None: ...


class AsyncpgExecutor:
    """A small read-only pool, opened on first use. The DSN is never logged nor put in an error."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: Any = None

    async def _acquire(self) -> Any:
        import asyncpg

        if self._pool is None:
            try:
                self._pool = await asyncpg.create_pool(
                    self._dsn,
                    min_size=1,
                    max_size=4,
                    command_timeout=20,
                    timeout=10,
                    server_settings={"default_transaction_read_only": "on", "statement_timeout": "15000"},
                )
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError):
                raise Unreachable("the mirror could not be reached") from None
        return self._pool

    async def fetch(self, sql: str, args: Sequence[Any]) -> list[Row]:
        import asyncpg

        pool = await self._acquire()
        try:
            records = await pool.fetch(sql, *args)
        except asyncpg.UndefinedTableError as error:
            raise MissingTable(str(error)) from None
        except (OSError, asyncpg.InterfaceError, TimeoutError):
            raise Unreachable("the mirror could not be reached") from None
        except asyncpg.PostgresError as error:
            raise MirrorError(f"the mirror answered an error ({type(error).__name__})") from None
        return [dict(record) for record in records]

    async def columns(self, schema: str, table: str) -> set[str]:
        rows = await self.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = $1 AND table_name = $2",
            [schema, table],
        )
        return {row["column_name"] for row in rows}

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None


def _day(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text[:10] if len(text) >= 10 and text[4] == "-" else None


def _idkey(identifier: str) -> tuple[int, str]:
    return (0, f"{int(identifier):012d}") if identifier.isdigit() else (1, identifier)


class PostgresReader:
    name = "postgres"

    def __init__(
        self,
        executor: Executor,
        *,
        schema: str = "raw",
        inactive_states: Iterable[int] = (0, 5),
        today: Callable[[], date] = date.today,
    ) -> None:
        if not _IDENT.match(schema):
            raise ValueError("the schema must be a plain identifier")
        self.executor = executor
        self.schema = schema
        self.inactive = tuple(inactive_states)
        self._today = today

    async def aclose(self) -> None:
        await self.executor.aclose()

    # ───────────────────────── SQL helpers ─────────────────────────

    async def _select(
        self, table: str, where: Sequence[tuple[str, Any]] = (), ids: tuple[str, set[str]] | None = None
    ) -> list[Row]:
        """`SELECT *` of a table with equality filters (column, value), optionally `column IN ids`."""
        if not _IDENT.match(table):
            raise ValueError("table")
        conditions, args = [], []
        for column, value in where:
            if not _IDENT.match(column):
                raise ValueError("column")
            args.append(value)
            conditions.append(f'"{column}" = ${len(args)}')
        chunks: list[list[str]] = [[]]
        if ids is not None:
            if not _IDENT.match(ids[0]):
                raise ValueError("column")
            wanted = sorted(ids[1])
            if not wanted:
                return []
            chunks = [wanted[i : i + _CHUNK] for i in range(0, len(wanted), _CHUNK)]
        rows: list[Row] = []
        for chunk in chunks:
            local_conditions, local_args = list(conditions), list(args)
            if ids is not None:
                marks = []
                for value in chunk:
                    local_args.append(value)
                    marks.append(f"${len(local_args)}")
                local_conditions.append(f'"{ids[0]}" IN ({", ".join(marks)})')
            sql = f'SELECT * FROM "{self.schema}"."{table}"'  # noqa: S608 - validated identifiers, values are bound
            if local_conditions:
                sql += " WHERE " + " AND ".join(local_conditions)
            try:
                rows.extend(await self.executor.fetch(sql, local_args))
            except MissingTable:
                raise BackendError(
                    f'the mirror has no table "{self.schema}"."{table}" (the documented schema: PROFILE.md, '
                    '"The postgres engine")'
                ) from None
            except MirrorError as error:
                raise BackendError(str(error)) from None
        return rows

    async def _by_id(self, table: str, identifiers: Iterable[Any]) -> dict[str, Row]:
        wanted = {str(i) for i in identifiers if i is not None}
        return {str(row["id"]): row for row in await self._select(table, ids=("id", wanted))}

    async def _project_context(self, projects: Iterable[Row]) -> tuple[dict[str, Row], dict[str, Row]]:
        companies = await self._by_id("boond_companies", (p.get("company_id") for p in projects))
        managers = await self._by_id("boond_resources", (p.get("main_manager_id") for p in projects))
        return companies, managers

    def _project(self, row: Row, companies: dict[str, Row], managers: dict[str, Row]) -> dict[str, Any]:
        company = companies.get(str(row["company_id"])) if row.get("company_id") is not None else None
        manager = managers.get(str(row["main_manager_id"])) if row.get("main_manager_id") is not None else None
        return mapping.project(row, company, manager, self._today())

    # ───────────────────────── people ─────────────────────────

    async def list_people(
        self, *, name: str | None, email: str | None, status: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        rows = await self._select("boond_resources")
        people = [mapping.person(row, self.inactive) for row in rows]
        if name:
            people = [p for p in people if name.casefold() in p["name"].casefold()]
        if email:
            people = [p for p in people if p.get("email", "").casefold() == email.casefold()]
        if status:
            people = [p for p in people if p["status"] == status]
        if kind:
            people = [p for p in people if p["kind"] == kind]
        people.sort(key=lambda p: (p["name"].casefold(), _idkey(p["id"])))
        return paginate(people, limit, offset)

    async def get_person(self, person_id: str) -> dict[str, Any]:
        rows = await self._select("boond_resources", [("id", person_id)])
        if not rows:
            raise NotFound(f"person {person_id} does not exist")
        return mapping.person(rows[0], self.inactive)

    # ───────────────────────── projects ─────────────────────────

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
        rows = await self._select("boond_projects", [("company_id", client_id)] if client_id else [])
        if person_id:
            reports = await self._select("boond_times_reports", [("resource_id", person_id)])
            times = await self._select("boond_times", ids=("times_report_id", {str(r["id"]) for r in reports}))
            booked = {str(t["project_id"]) for t in times if t.get("project_id") is not None}
            rows = [r for r in rows if str(r["id"]) in booked]
        companies, managers = await self._project_context(rows)
        projects = [self._project(r, companies, managers) for r in rows]
        if status:
            projects = [p for p in projects if p["status"] == status]
        if name:
            projects = [p for p in projects if name.casefold() in p["name"].casefold()]
        projects.sort(key=lambda p: (p["name"].casefold(), _idkey(p["id"])))
        return paginate(projects, limit, offset)

    async def get_project(self, project_id: str) -> dict[str, Any]:
        rows = await self._select("boond_projects", [("id", project_id)])
        if not rows:
            raise NotFound(f"project {project_id} does not exist")
        companies, managers = await self._project_context(rows)
        return self._project(rows[0], companies, managers)

    # ───────────────────────── orders ─────────────────────────

    async def _orders(self, rows: list[Row]) -> list[dict[str, Any]]:
        projects = await self._by_id("boond_projects", (r.get("project_id") for r in rows))
        companies = await self._by_id("boond_companies", (p.get("company_id") for p in projects.values()))
        out = []
        for row in rows:
            project = projects.get(str(row.get("project_id")))
            company = companies.get(str(project["company_id"])) if project and project.get("company_id") else None
            out.append(mapping.order(row, project, company))
        return out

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
        where: list[tuple[str, Any]] = []
        if project_id:
            where.append(("project_id", project_id))
        if customer_po_reference:
            where.append(("reference", customer_po_reference))
        rows = await self._select("boond_orders", where)
        if client_id:
            of_client = await self._select("boond_projects", [("company_id", client_id)])
            wanted = {str(p["id"]) for p in of_client}
            rows = [r for r in rows if str(r.get("project_id")) in wanted]
        orders = await self._orders(rows)
        if status:
            orders = [o for o in orders if o["status"] == status]
        if with_remaining_only:
            from decimal import Decimal

            orders = [o for o in orders if Decimal(o["remaining_amount"]) > 0]
        orders.sort(key=lambda o: _idkey(o["id"]))
        return paginate(orders, limit, offset)

    async def get_order(self, order_id: str) -> dict[str, Any]:
        rows = await self._select("boond_orders", [("id", order_id)])
        if not rows:
            raise NotFound(f"order {order_id} does not exist")
        return (await self._orders(rows))[0]

    # ───────────────────────── timesheets ─────────────────────────

    async def _timesheets(self, reports: list[Row], *, with_lines: bool) -> list[dict[str, Any]]:
        times = await self._select("boond_times", ids=("times_report_id", {str(r["id"]) for r in reports}))
        by_report: dict[str, list[Row]] = {}
        for row in times:
            by_report.setdefault(str(row["times_report_id"]), []).append(row)
        owners = await self._by_id("boond_resources", (r.get("resource_id") for r in reports))
        return [
            mapping.timesheet(
                r,
                owners.get(str(r.get("resource_id"))),
                by_report.get(str(r["id"]), []),
                with_lines=with_lines,
            )
            for r in reports
        ]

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
        where: list[tuple[str, Any]] = [("term", month)]
        if person_id:
            where.append(("resource_id", person_id))
        if state:
            where.append(("state", _REPORT_STATE_OF[state]))
        reports = await self._select("boond_times_reports", where)
        if project_id:
            booked = await self._select("boond_times", [("project_id", project_id)])
            wanted = {str(t["times_report_id"]) for t in booked}
            reports = [r for r in reports if str(r["id"]) in wanted]
        sheets = await self._timesheets(reports, with_lines=False)
        sheets.sort(key=lambda s: (s["person"]["name"].casefold(), _idkey(s["id"])))
        return paginate(sheets, limit, offset)

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]:
        reports = await self._select("boond_times_reports", [("id", timesheet_id)])
        if not reports:
            raise NotFound(f"timesheet {timesheet_id} does not exist")
        return (await self._timesheets(reports, with_lines=True))[0]

    # ───────────────────────── deliveries ─────────────────────────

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
        raise NotSupported(DELIVERIES_NOT_SUPPORTED)

    # ───────────────────────── invoices ─────────────────────────

    async def _invoices(self, rows: list[Row]) -> list[dict[str, Any]]:
        orders = await self._by_id("boond_orders", (r.get("order_id") for r in rows))
        projects = await self._by_id("boond_projects", (o.get("project_id") for o in orders.values()))
        companies = await self._by_id("boond_companies", (p.get("company_id") for p in projects.values()))
        out = []
        for row in rows:
            order = orders.get(str(row.get("order_id")))
            project = projects.get(str(order.get("project_id"))) if order else None
            company = companies.get(str(project["company_id"])) if project and project.get("company_id") else None
            out.append(mapping.invoice(row, order, project, company))
        return out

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
        where: list[tuple[str, Any]] = []
        if order_id:
            where.append(("order_id", order_id))
        if state:
            # `cancelled` has no code: BoondManager deletes a draft, so nothing matches (-1).
            where.append(("state", _INVOICE_STATE_OF.get(state, -1)))
        if number:
            where.append(("reference", number))
        rows = await self._select("boond_invoices", where)
        if client_id or project_id:
            project_where = [("company_id", client_id)] if client_id else []
            projects = await self._select("boond_projects", project_where)
            project_ids = {str(p["id"]) for p in projects}
            if project_id:
                project_ids &= {project_id}
            orders = await self._select("boond_orders", ids=("project_id", project_ids))
            wanted = {str(o["id"]) for o in orders}
            rows = [r for r in rows if str(r.get("order_id")) in wanted]
        if period:
            rows = [r for r in rows if (_day(r.get("start_date")) or "")[:7] == period]
        invoices = await self._invoices(rows)
        invoices.sort(key=lambda i: _idkey(i["id"]))
        return paginate(invoices, limit, offset)

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        rows = await self._select("boond_invoices", [("id", invoice_id)])
        if not rows:
            raise NotFound(f"invoice {invoice_id} does not exist")
        return (await self._invoices(rows))[0]

    # ───────────────────────── absences ─────────────────────────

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
        where: list[tuple[str, Any]] = []
        if person_id:
            where.append(("absences_report__resource__id", person_id))
        rows = await self._select("boond_absences", where)
        # The person's work e-mail (the join key of the HR profile) is the mirror's `boond_resources.email1`.
        owners = await self._by_id("boond_resources", (r.get("absences_report__resource__id") for r in rows))
        absences = [mapping.absence(r, owners.get(str(r.get("absences_report__resource__id")))) for r in rows]
        if email:
            absences = [a for a in absences if a["person"].get("email", "").casefold() == email.casefold()]
        if kind:
            absences = [a for a in absences if a["kind"] == kind]
        if state:
            absences = [a for a in absences if a["state"] == state]
        absences = [a for a in absences if overlaps(a["start_date"], a["end_date"], start, end)]
        absences.sort(key=lambda a: (a["start_date"], _idkey(a["id"])))
        return paginate(absences, limit, offset)

    # ───────────────────────── expense lines ─────────────────────────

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
        if "has_attachment" not in await self._columns("boond_expenses"):
            raise NotSupported(
                'the mirror\'s boond_expenses has no has_attachment column (PROFILE.md, "The postgres engine")'
            )
        where: list[tuple[str, Any]] = []
        if person_id:
            where.append(("expenses_report__resource__id", person_id))
        if report_id:
            where.append(("expenses_report__id", report_id))
        if project_id:
            where.append(("project__id", project_id))
        if state:
            where.append(("expenses_report__state", _REPORT_STATE_OF[state]))
        rows = await self._select("boond_expenses", where)
        lines = [mapping.expense_line(r, has_receipt=bool(r.get("has_attachment"))) for r in rows]
        if rebillable is not None:
            lines = [line for line in lines if line["rebillable"] is rebillable]
        if start:
            lines = [line for line in lines if line["date"] >= start.isoformat()]
        if end:
            lines = [line for line in lines if line["date"] <= end.isoformat()]
        lines.sort(key=lambda line: (line["date"], line["id"]))
        return paginate(lines, limit, offset)

    async def _columns(self, table: str) -> set[str]:
        try:
            columns = await self.executor.columns(self.schema, table)
        except MirrorError as error:
            raise BackendError(str(error)) from None
        if not columns:
            raise BackendError(
                f'the mirror has no table "{self.schema}"."{table}" '
                '(the documented schema: PROFILE.md, "The postgres engine")'
            )
        return columns


def build_postgres_reader(settings: Settings) -> PostgresReader:
    """The reader of a configuration (`BOOND_READ_ENGINE=postgres`); it opens no connection until its first read."""
    if settings.postgres_dsn is None:
        raise ValueError("BOOND_POSTGRES_DSN is not set")
    return PostgresReader(
        AsyncpgExecutor(settings.postgres_dsn.get_secret_value()),
        schema=settings.postgres_schema,
        inactive_states=settings.inactive_resource_states,
    )
