# SPDX-License-Identifier: Apache-2.0
"""What an engine implements: how the server reads, and how it writes.

A **reader** serves the fourteen reads of the profile (`api`, `postgres`, the seeded fake). A **writer** serves
the five writes (the REST API, the fake). The server composes one of each (`Backend`): `postgres` reads and `api`
writes, or `api` for both. They receive only validated, typed values: filters are fields, never a query string of
the system. A reader that cannot serve a filter or a field raises `NotSupported` and never approximates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol

from ..profile import Page


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    quantity: str
    unit: str
    unit_price: str
    amount: str
    person_id: str | None = None
    timesheet_id: str | None = None
    delivery_id: str | None = None
    expense_line_id: str | None = None


@dataclass(frozen=True)
class NewInvoice:
    """A draft invoice, validated: the lines carry the server's exact amounts."""

    order_id: str
    period: str | None
    reference: str | None
    note: str | None
    lines: list[InvoiceLine] = field(default_factory=list)

    @property
    def total_excl_tax(self) -> str:
        from decimal import Decimal

        from ..profile import money

        return money(sum((Decimal(line.amount) for line in self.lines), Decimal(0)))


class Reader(Protocol):
    name: str

    async def list_people(
        self, *, name: str | None, email: str | None, status: str | None, kind: str | None, limit: int, offset: int
    ) -> Page: ...

    async def get_person(self, person_id: str) -> dict[str, Any]: ...

    async def list_projects(
        self,
        *,
        client_id: str | None,
        status: str | None,
        person_id: str | None,
        name: str | None,
        limit: int,
        offset: int,
    ) -> Page: ...

    async def get_project(self, project_id: str) -> dict[str, Any]: ...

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
    ) -> Page: ...

    async def get_order(self, order_id: str) -> dict[str, Any]:
        """The order, with its `rates` when the system holds them."""
        ...

    async def list_timesheets(
        self,
        *,
        month: str,
        person_id: str | None,
        project_id: str | None,
        state: str | None,
        limit: int,
        offset: int,
    ) -> Page: ...

    async def get_timesheet(self, timesheet_id: str) -> dict[str, Any]: ...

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
    ) -> Page: ...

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
    ) -> Page: ...

    async def get_invoice(self, invoice_id: str) -> dict[str, Any]: ...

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
    ) -> Page: ...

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
    ) -> Page: ...


class HrReader(Protocol):
    """The two reads of `hr-admin/hr-admin@1` that need BoondManager's per-person routes (advantages, contracts)."""

    async def list_pay_variables(
        self, *, period: str, person_id: str | None, kind: str | None, limit: int, offset: int
    ) -> Page:
        """The paid advantages of `period` as pay variables (hr.py). `person_id` narrows the calls to one person."""
        ...

    async def list_movements(
        self, *, kind: str | None, start: date | None, end: date | None, person_id: str | None, limit: int, offset: int
    ) -> Page:
        """Arrivals and departures from the contracts' dates (hr.py)."""
        ...


class Writer(Protocol):
    name: str

    async def draft_of_action(self, order_id: str, action_key: str) -> dict[str, Any] | None:
        """The draft this `action_key` already made (replay after a restart), or None."""
        ...

    async def drafts_of(self, order_id: str, period: str | None) -> list[dict[str, Any]]:
        """The non-cancelled drafts of an order for a period (`None`: any draft of the order without a period)."""
        ...

    async def create_invoice_draft(self, new: NewInvoice, *, action_key: str) -> dict[str, Any]:
        """Create the draft and return it as an `invoice` of the profile, with its `lines` and the server's totals.
        Raises `NotFound` (order), `Conflict("order_closed")`."""
        ...

    async def discard_invoice_draft(self, invoice_id: str, reason: str | None) -> dict[str, Any]:
        """Discard a draft: `{invoice_id, state, previous_state, discarded}`. `NotFound`; `Conflict("not_a_draft")`."""
        ...

    async def decide_expense_line(
        self, expense_line_id: str, target: Literal["validated", "rejected", "submitted"], comment: str | None
    ) -> dict[str, Any]:
        """Move the line (its report: see PROFILE.md) to `target`: `{expense_line_id, state, previous_state, changed}`.
        `NotFound`; `Conflict("not_submitted")` (validate, reject), `Conflict("already_processed")` (reopen)."""
        ...


class Backend(Reader, HrReader, Writer, Protocol):
    """One reader and one writer, as the server composes them."""

    def describe(self) -> dict[str, Any]:
        """`{instance?, provider, entity?}` for `get_provider`."""
        ...

    async def aclose(self) -> None: ...


@dataclass
class Composite:
    """A reader and a writer presented as one backend."""

    reader: Reader
    writer: Writer
    provider: dict[str, Any]
    #: Who serves the HR reads whose routes the mirror does not hold: always the REST reader.
    hr: HrReader | None = None
    closers: list[Any] = field(default_factory=list)
    name: str = "composite"

    def describe(self) -> dict[str, Any]:
        return dict(self.provider)

    async def aclose(self) -> None:
        for closer in self.closers:
            await closer()

    def __getattr__(self, attribute: str) -> Any:
        if attribute in _WRITER_METHODS:
            return getattr(self.writer, attribute)
        if attribute in _HR_METHODS and self.hr is not None:
            return getattr(self.hr, attribute)
        return getattr(self.reader, attribute)


_HR_METHODS = frozenset({"list_pay_variables", "list_movements"})
_WRITER_METHODS = frozenset(
    {"draft_of_action", "drafts_of", "create_invoice_draft", "discard_invoice_draft", "decide_expense_line"}
)
