# SPDX-License-Identifier: Apache-2.0
"""What this server serves of each BoondManager record: one table, read by every tool.

Everything is an ALLOW-list. A field BoondManager answers and this table does not name is dropped; a field a caller
sends and this table does not list as writable is refused before any call. Names are BoondManager's own, from its
public OpenAPI (https://doc.boondmanager.com/api/, read 2026-12-24), so a caller finds the same word in the product's
documentation. `title` is served although that page shows no `title` anywhere: its generator drops the word, and the
field is read on real records.

What is left out on purpose: pay and what gives it away (salaries, daily costs, margins, expenses of a mission),
bank details, birth, health and civil data, a person's home address, evaluations and free comments on a person,
contracts, absences, and the actions logged on a candidate or an employee. `FORBIDDEN` is the second lock, on names,
at any depth of an answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

#: The kinds of value a field takes, checked before anything is sent.
TEXT: Final = "text"
CODE: Final = "code"  # a whole number of the tenant's dictionary
INTEGER: Final = "integer"
NUMBER: Final = "number"
BOOLEAN: Final = "boolean"
DAY: Final = "day"  # YYYY-MM-DD, or empty
START: Final = "start"  # a day, or the word `immediate`
MOMENT: Final = "moment"  # YYYY-MM-DD, or YYYY-MM-DDTHH:MM:SS+ZZZZ
WORDS: Final = "words"  # a list of texts
NUMBERS: Final = "numbers"  # a list of numbers
REASON: Final = "reason"  # {typeOf: a code, detail: a text}

#: Never served nor taken, whatever the table says: a name that carries pay, a cost, a bank detail or private data.
FORBIDDEN: Final = re.compile(
    r"salar|wage|remuneration|payslip|cost|margin|profitab|chargefactor|advantage|expense|scale"
    r"|bank|iban|\bbic\b|swift|factor|health|birth|nationality|situation|evaluation|administrativecomments",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RecordType:
    """One kind of record: where it lives, what is read, what may be written."""

    name: str
    path: str
    #: The JSON:API type BoondManager gives it, when it is not `name`.
    wire: str
    #: The fields that name a record to a person, joined by a space.
    titles: tuple[str, ...]
    #: Fields a caller may write, each with its kind.
    fields: dict[str, str]
    #: Fields only read.
    read_only: tuple[str, ...] = ()
    #: Links a caller may write: the link and the record types it may name.
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Links only read.
    read_only_links: tuple[str, ...] = ()
    #: What a creation needs, fields and links alike.
    required: tuple[str, ...] = ()
    #: `/{path}/{id}/information` holds the whole record; else `/{path}/{id}` does.
    tab: bool = True
    writable: bool = True
    searchable: bool = True
    #: The query parameters of a search on the state and on the type.
    state_filter: str | None = "states"
    type_filter: str | None = None
    #: BoondManager's reference prefix: `CSOC12` in `keywords` keeps what belongs to company 12.
    reference: str | None = None
    #: Where a record may be created but never edited, the links set at its creation only.
    creation_only: tuple[str, ...] = ()

    @property
    def readable(self) -> frozenset[str]:
        return frozenset((*self.fields, *self.read_only))

    @property
    def readable_links(self) -> frozenset[str]:
        return frozenset((*self.links, *self.read_only_links))

    def where(self, record_id: str) -> str:
        return f"/{self.path}/{record_id}" + ("/information" if self.tab else "")


def _kinds(**listed: str) -> dict[str, str]:
    """`text="a b"` is `{"a": "text", "b": "text"}`."""
    return {name: kind for kind, names in listed.items() for name in names.split()}


_DATES = ("creationDate", "updateDate")
_MONEY = ("currency", "currencyAgency", "exchangeRate", "exchangeRateAgency")
_OWNERS = {"mainManager": ("resource",), "agency": ("agency",), "pole": ("pole",)}
_CLIENT = {"company": ("company",), "contact": ("contact",)}
_PLACE = "address postcode town country subDivision"

#: The records an action may be logged on. Never a candidate nor an employee: those are personnel notes.
ACTION_PARENTS: Final = ("contact", "company", "opportunity", "project", "order", "invoice", "purchase")

TYPES: Final[dict[str, RecordType]] = {
    entry.name: entry
    for entry in (
        RecordType(
            "company", "companies", "company", ("name",),
            _kinds(
                text=f"name website phone1 {_PLACE} number expertiseArea informationComments vatNumber "
                "registrationNumber legalStatus registeredOffice apeCode",
                code="state", integer="staff", words="departments", reason="origin",
            ),
            _DATES, {**_OWNERS, "parentCompany": ("company",)}, ("subsidiaries",),
            required=("name",), reference="CSOC",
        ),
        RecordType(
            "contact", "contacts", "contact", ("firstName", "lastName"),
            _kinds(
                text=f"firstName lastName email1 email2 email3 phone1 phone2 {_PLACE} department function "
                "informationComments",
                code="state civility", words="activityAreas tools typesOf", reason="origin",
            ),
            _DATES, {**_OWNERS, "company": ("company",)},
            required=("firstName", "lastName", "company"), reference="CCON",
        ),
        RecordType(
            "opportunity", "opportunities", "opportunity", ("title",),
            _kinds(
                text="title reference criteria expertiseArea place", code="state typeOf", integer="duration",
                number="estimatesExcludingTax turnoverEstimatedExcludingTax weighting", boolean="isVisible",
                start="startDate", day="endDate closingDate answerDate", words="activityAreas tools",
                reason="origin stateReason",
            ),
            (*_DATES, *_MONEY, "mode", "turnoverWeightedExcludingTax", "numberOfActivePositionings"),
            {**_OWNERS, **_CLIENT, "hrManager": ("resource",)},
            required=("title",), state_filter="opportunityStates", type_filter="opportunityTypes", reference="AO",
        ),
        RecordType(
            "project", "projects", "project", ("reference",),
            _kinds(
                text=f"reference {_PLACE} informationComments", code="state typeOf", day="startDate endDate",
                reason="stateReason",
            ),
            (*_DATES, *_MONEY, "mode", "turnoverSimulatedExcludingTax"),
            {
                **_OWNERS, **_CLIENT, "technical": ("contact",), "opportunity": ("opportunity",),
                "intermediaryCompany": ("company",), "intermediaryContact": ("contact",),
            },
            required=("typeOf",), state_filter="projectStates", type_filter="projectTypes", reference="PRJ",
            creation_only=("opportunity", "intermediaryCompany", "intermediaryContact"),
        ),
        RecordType(
            "order", "orders", "order", ("number", "reference"),
            _kinds(
                text="number reference language informationComments", code="state paymentMethod paymentTerm",
                number="turnoverOrderedExcludingTax", boolean="customerAgreement billingCapBlocked",
                day="date startDate endDate", numbers="taxRates",
            ),
            (*_DATES, "typeOf", "turnoverInvoicedExcludingTax", "deltaInvoicedExcludingTax"),
            {"mainManager": ("resource",), "project": ("project",)},
            required=("number", "project"), reference="BDC", creation_only=("project",),
        ),
        RecordType(
            "delivery", "deliveries", "delivery", ("title",),
            _kinds(
                text="title informationComments conditions", code="state typeOf", day="startDate endDate",
                number="averageDailyPriceExcludingTax numberOfDaysInvoicedOrQuantity numberOfDaysFree",
            ),
            (*_DATES, "turnoverSimulatedExcludingTax", "occupationRate"),
            {"project": ("project",), "dependsOn": ("resource", "product")},
            required=("project", "dependsOn"), tab=False, searchable=False, state_filter=None,
            creation_only=("project",),
        ),
        RecordType(
            "positioning", "positionings", "positioning", (),
            _kinds(
                text="informationComments", code="state", day="startDate endDate", boolean="includedInSimulation",
                number="averageDailyPriceExcludingTax numberOfDaysInvoicedOrQuantity numberOfDaysFree",
                reason="stateReason",
            ),
            (*_DATES, "turnoverSimulatedExcludingTax", "occupationRate"),
            {
                "opportunity": ("opportunity",), "project": ("project",),
                "dependsOn": ("resource", "candidate", "product"),
            },
            required=("opportunity", "dependsOn"), tab=False, state_filter="positioningStates",
            creation_only=("opportunity",),
        ),
        RecordType(
            "action", "actions", "action", ("title",),
            _kinds(text="title text location", code="typeOf", moment="startDate endDate"),
            _DATES,
            {"mainManager": ("resource",), "company": ("company",), "dependsOn": ACTION_PARENTS},
            required=("typeOf", "dependsOn"), tab=False, state_filter=None, type_filter="actionTypes",
            creation_only=("company", "dependsOn"),
        ),
        RecordType(
            "product", "products", "product", ("name",),
            _kinds(
                text="name reference", code="state subscription", number="priceExcludingTax", numbers="taxRates",
            ),
            (*_DATES, *_MONEY, "priceIncludingTax"), dict(_OWNERS),
            required=("name", "mainManager", "agency"), state_filter="productStates", type_filter="productTypes",
            reference="PROD",
        ),
        RecordType(
            "purchase", "purchases", "purchase", ("title",),
            _kinds(
                text="title reference number informationComments",
                code="state typeOf subscription paymentMethod paymentTerm", number="quantity amountExcludingTax",
                day="date startDate endDate", numbers="taxRates", boolean="toReinvoice",
            ),
            (*_DATES, *_MONEY, "amountIncludingTax", "totalAmountExcludingTax", "totalAmountIncludingTax",
             "engagedPaymentsAmountExcludingTax", "deltaExcludingTax"),
            {**_OWNERS, **_CLIENT, "project": ("project",), "delivery": ("delivery",)},
            required=("title",), state_filter="purchaseStates", type_filter="purchaseTypes", reference="ACH",
            creation_only=("project", "delivery"),
        ),
        RecordType(
            "candidate", "candidates", "candidate", ("firstName", "lastName"),
            _kinds(
                text="title firstName lastName email1 phone1", code="state typeOf civility availability",
                boolean="isVisible", words="mobilityAreas", reason="source stateReason",
            ),
            (*_DATES, "numberOfActivePositionings"), {**_OWNERS, "hrManager": ("resource",)},
            required=("firstName", "lastName"), state_filter="candidateStates", type_filter="candidateTypes",
            reference="CAND",
        ),
        RecordType(
            "resource", "resources", "resource", ("firstName", "lastName"),
            _kinds(
                text="title function firstName lastName email1 phone1 availability", code="state typeOf civility",
                number="averageDailyPriceExcludingTax", boolean="isVisible forceAvailability", words="mobilityAreas",
            ),
            (*_DATES, "reference", "realAvailability", "numberOfActivePositionings"),
            {**_OWNERS, "hrManager": ("resource",)},
            required=("firstName", "lastName", "email1", "mainManager", "agency"), state_filter="resourceStates",
            type_filter="resourceTypes", reference="COMP",
        ),
        # Read only: these are accounts, and what they hold is decided elsewhere.
        RecordType(
            "invoice", "invoices", "invoice", ("reference",), {},
            (*_DATES, *_MONEY, "reference", "state", "date", "startDate", "endDate", "expectedPaymentDate",
             "performedPaymentDate", "paymentMethod", "isCreditNote", "closed", "sendingState",
             "turnoverInvoicedExcludingTax", "turnoverInvoicedIncludingTax", "totalPayableIncludingTax"),
            {}, ("order",), tab=False, writable=False, reference="FACT",
        ),
        RecordType(
            "provider_invoice", "provider-invoices", "providerinvoice", ("reference",), {},
            (*_DATES, *_MONEY, "reference", "state", "paymentState", "invoiceDate", "dueDate", "paidDate",
             "startDate", "endDate", "amountExcludingTax", "amountIncludingTax", "isCreditNote", "vatNumber"),
            {}, ("mainManager", "agency", "providerCompany", "providerContact"), tab=False, writable=False,
            state_filter=None,
        ),
        RecordType(
            "payment", "payments", "payment", ("number",), {},
            (*_DATES, "number", "state", "date", "startDate", "endDate", "expectedDate", "performedDate",
             "paymentMethod", "amountExcludingTax", "amountIncludingTax", "numberOfFiles"),
            {}, ("purchase", "providerInvoice"), tab=False, writable=False, state_filter="paymentStates",
        ),
        RecordType(
            "agency", "agencies", "agency", ("name",), {}, ("name", "state", "town", "country"), tab=False,
            writable=False,
        ),
        RecordType("pole", "poles", "pole", ("name",), {}, ("name", "state"), tab=False, writable=False),
    )
}  # fmt: skip

WRITABLE: Final = tuple(name for name, entry in TYPES.items() if entry.writable)
_BY_WIRE: Final = {entry.wire: entry for entry in TYPES.values()}


def by_wire(wire: str) -> RecordType | None:
    """The record type of a JSON:API type, whatever its letter case (`providerInvoice`, `providerinvoice`)."""
    return _BY_WIRE.get(wire.lower())


#: The dictionary lists a field's codes may come from, the first that exists; `{}` is the record type on the wire.
CODE_LISTS: Final[dict[str, tuple[str, ...]]] = {
    "state": ("state.{}",),
    "typeOf": ("typeOf.{}",),
    "subscription": ("typeOf.subscription",),
    "civility": ("civility",),
    "availability": ("availability",),
    "paymentMethod": ("paymentMethod",),
    "paymentTerm": ("paymentTerm",),
}
#: Where a record type takes another's list: an opportunity's types are the projects'; an action's, its parents'.
CODE_LISTS_OF: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    ("opportunity", "typeOf"): ("typeOf.opportunity", "typeOf.project"),
}
