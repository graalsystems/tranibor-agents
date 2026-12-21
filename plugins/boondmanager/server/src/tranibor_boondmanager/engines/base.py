# SPDX-License-Identifier: Apache-2.0
"""What an engine implements: how the server reads, and how it writes.

A **reader** serves the reads of the profiles and a **writer** the writes, both on BoondManager's REST API
or on the seeded fake. The server composes one of each (`Backend`). They receive only validated, typed values:
filters are fields, never a query string of the system. A reader that cannot serve a filter or a field raises
`NotSupported` and never approximates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol

from ..profile import Page
from ..purchases import NewPurchase, PaymentRecord, PaymentWrite, PurchaseRecord, Words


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


@dataclass(frozen=True)
class NewExpenseLine:
    """One line `record_card_expenses` adds, validated. `title` already carries the `[source:<id>]` marker, first."""

    source_id: str
    date: str
    expense_type_id: str
    amount: str
    title: str
    vat_amount: str | None = None
    currency: str | None = None


class Reader(Protocol):
    name: str

    async def expense_types(self, person_id: str) -> list[dict[str, Any]]:
        """The expense types in use for this person (`{id, name, vat_rate?}`). `NotFound` (person)."""
        ...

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


class CrmBackend(Protocol):
    """`crm/crm@1`: the reads, and logging an activity and deleting one the platform logged. A separate engine
    (`engines/crm_api.py`, `engines/crm_fake.py`) over the same client and counter as the time-billing one."""

    async def list_companies(self, *, name: str | None, status_code: str | None, limit: int, offset: int) -> Page: ...

    async def get_company(self, company_id: str) -> dict[str, Any]: ...

    async def list_contacts(
        self,
        *,
        company_id: str | None,
        name: str | None,
        email: str | None,
        status_code: str | None,
        limit: int,
        offset: int,
    ) -> Page: ...

    async def get_contact(self, contact_id: str) -> dict[str, Any]: ...

    async def list_opportunities(
        self,
        *,
        company_id: str | None,
        contact_id: str | None,
        outcome: str | None,
        start: date | None,
        end: date | None,
        limit: int,
        offset: int,
    ) -> Page: ...

    async def get_opportunity(self, opportunity_id: str) -> dict[str, Any]: ...

    async def list_activity_types(self, *, about: str, limit: int, offset: int) -> Page: ...

    async def list_activities(
        self,
        *,
        scope: tuple[str, str],
        start: date | None,
        end: date | None,
        type_id: str | None,
        limit: int,
        offset: int,
    ) -> Page: ...

    async def activity_of_action(self, about: str, about_id: str, action_key: str) -> dict[str, Any] | None:
        """The activity a governed action already logged on that record (the key its text carries), if any."""
        ...

    async def log_activity(
        self,
        *,
        about: str,
        about_id: str,
        type_id: str,
        day: date,
        title: str | None,
        text: str,
        action_key: str,
    ) -> dict[str, Any]: ...

    async def delete_activity(self, activity_id: str) -> dict[str, Any]: ...


class ExpenseWriter(Protocol):
    """`expenses/expenses@1`: a person's monthly expense report, and lines added to it.

    A report is `{id, month, state, editable, closed, lines}`: `state` in the profile's words (draft, submitted,
    validated, rejected), `lines` each `{id, title}` (the title carries the `[source:<id>]` markers)."""

    async def find_expense_report(self, person_id: str, month: str) -> dict[str, Any] | None:
        """The report of this person and month, or None. `NotFound` (person)."""
        ...

    async def create_expense_report(self, person_id: str, month: str) -> dict[str, Any]:
        """Create the report (empty, a draft); one that a concurrent call created is returned instead."""
        ...

    async def append_expense_lines(self, report_id: str, lines: list[NewExpenseLine]) -> dict[str, Any]:
        """Re-read the report, add the lines whose marker it does not hold yet, keep every line it had, and return the
        report as read AFTER the write. `Conflict` when the report is no longer editable."""
        ...


class PurchasesBackend(Protocol):
    """`purchases/purchases@1`: a company's purchases ("achats"), their payments, and a document on a payment.

    A separate engine (`engines/purchases_api.py`, `engines/purchases_fake.py`), as the CRM's is. It reads and writes
    records (`purchases.PurchaseRecord`, `purchases.PaymentRecord`); which payment a month goes to, and what is
    written on it, is decided by the tools (`purchase_tools.py`), the same whatever the engine."""

    async def words(self) -> Words:
        """The tenant's payment states, purchase states and types, payment methods."""
        ...

    async def agencies(self) -> list[tuple[str, str]]:
        """The agencies, `(id, name)`, in the system's order."""
        ...

    async def search_purchases(self, text: str) -> list[PurchaseRecord]:
        """The purchases the system finds for `text` (its own keyword search); the caller filters them again."""
        ...

    async def purchase(self, purchase_id: str) -> PurchaseRecord:
        """One purchase, complete. `NotFound`."""
        ...

    async def payments(self, purchase_id: str, *, details_for: str | None) -> list[PaymentRecord]:
        """The purchase's payments. Those of the month `details_for` (`*`: every month) are read whole, comments
        included; the others may come without their comments (`None`). `NotFound` (purchase)."""
        ...

    async def payment(self, payment_id: str) -> PaymentRecord:
        """One payment, whole. `NotFound`."""
        ...

    async def create_purchase(self, new: NewPurchase) -> str:
        """Create the purchase; its id."""
        ...

    async def create_payment(self, purchase_id: str, write: PaymentWrite) -> str:
        """Create a payment of the purchase; its id."""
        ...

    async def update_payment(self, payment_id: str, write: PaymentWrite) -> None: ...

    async def attach_document(self, payment_id: str, filename: str, content: bytes) -> str | None:
        """Attach a PDF to the payment; the document's id when the system names it."""
        ...


class Backend(Reader, HrReader, Writer, ExpenseWriter, Protocol):
    """One reader and one writer, as the server composes them."""

    def describe(self) -> dict[str, Any]:
        """`{instance?, provider, entity?}` for `get_provider`."""
        ...

    async def aclose(self) -> None: ...


@dataclass
class Composite:
    """A reader and a writer presented as one backend."""

    reader: Reader  # it serves the HR reads too (`HrReader`)
    writer: Writer  # and the expense reports (`ExpenseWriter`)
    provider: dict[str, Any]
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
        return getattr(self.reader, attribute)


_WRITER_METHODS = frozenset(
    {
        "draft_of_action",
        "drafts_of",
        "create_invoice_draft",
        "discard_invoice_draft",
        "decide_expense_line",
        "find_expense_report",
        "create_expense_report",
        "append_expense_lines",
    }
)
