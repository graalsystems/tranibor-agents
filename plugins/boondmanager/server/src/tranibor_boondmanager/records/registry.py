# SPDX-License-Identifier: Apache-2.0
"""What this server serves of each BoondManager record: one table, read by every tool.

Everything is an ALLOW-list. A field BoondManager answers and this table does not name is dropped; a field a caller
sends and this table does not list as writable is refused before any call. Names are BoondManager's own, from its
public OpenAPI (https://doc.boondmanager.com/api/, read 2026-12-24), so a caller finds the same word in the product's
documentation. `title` is served although that page shows no `title` anywhere: its generator drops the word, and the
field is read on real records.

What is sensitive is coded here and closed: `FAMILIES` names each kind of it, an administrator opens the ones they
answer for (`sensitive_data`), and `served()` gives the table that results. A closed family is not read either: its
record types are refused, its fields are not in the table. `FORBIDDEN` is the second lock, on names, at any depth of an
answer; `NEVER` is what no setting opens: bank details, and the social security number.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any, Final

#: The kinds of value a field takes, checked before anything is sent.
TEXT: Final = "text"
CODE: Final = "code"  # a whole number of the tenant's dictionary
INTEGER: Final = "integer"
NUMBER: Final = "number"
BOOLEAN: Final = "boolean"
DAY: Final = "day"  # YYYY-MM-DD, or empty
START: Final = "start"  # a day, or the word `immediate`
MONTH: Final = "month"  # YYYY-MM
MOMENT: Final = "moment"  # YYYY-MM-DD, or YYYY-MM-DDTHH:MM:SS+ZZZZ
WORDS: Final = "words"  # a list of texts
NUMBERS: Final = "numbers"  # a list of numbers
REASON: Final = "reason"  # {typeOf: a code, detail: a text}
#: Only inside a row: `3` for a caller, `{"reference": 3}` for BoondManager.
REFERENCE: Final = "reference"
#: Only inside a row: `"12"` for a caller, `{"id": "12"}` for BoondManager, `{"data": null}` when there is none.
LINK: Final = "link"
#: Only inside a row: `{"reference": 3, "name": "Home"}`, which BoondManager wants with both.
PLACE: Final = "place"


def one_of(*words: str) -> str:
    return "one of " + "|".join(words)


@dataclass(frozen=True)
class Rows:
    """A field that holds a list of objects (or one object, `single`). It is written whole."""

    keys: dict[str, str]
    required: tuple[str, ...] = ()
    single: bool = False
    #: What a line BoondManager already holds carries and a caller does not see: sent back as it was read, or the
    #: write would drop it.
    echo: tuple[str, ...] = ()
    #: The keys BoondManager wants in every line even when there is nothing to say, and what nothing is.
    blank: dict[str, Any] = field(default_factory=dict)


Kind = str | Rows

#: Each kind of sensitive data an administrator may open, and what it covers.
FAMILIES: Final[dict[str, str]] = {
    "activity_reports": "timesheets, expense reports and the validations waiting on them",
    "absences": "leave requests, leave accounts and inactivities",
    "pay": "employment contracts, advantages and the salary a candidate has or wants",
    "costs": "daily costs, margins, simulations and the reporting built on them",
    "private_data": "address, birth, civil status, comments and evaluations of a candidate or an employee",
    "personnel_actions": "the actions logged on a candidate or an employee",
    "documents": "the files attached to a record, CVs and contracts included",
    "accounts": "BoondManager user accounts, webhooks and its activity log, which quotes records of every kind",
}

#: No setting opens it: a bank detail, a factoring company's details, a social security number.
NEVER: Final = re.compile(r"bank|iban|bic$|swift|factor(?!$)|healthcare", re.IGNORECASE)
#: Served only by a record type or a field of an opened family: a name that carries pay, a cost or private data.
FORBIDDEN: Final = re.compile(
    NEVER.pattern + r"|salar|wage|remuneration|payslip|cost|margin|profitab|chargefactor|advantage|expense|scale"
    r"|birth|nationality|situation|evaluation|administrativecomments",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Extra:
    """The fields a family adds to an ordinary record type."""

    fields: dict[str, Kind] = field(default_factory=dict)
    read_only: tuple[str, ...] = ()
    #: The dates a search may then be bounded on: they tell what the family holds.
    periods: tuple[str, ...] = ()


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
    fields: dict[str, Kind]
    #: Fields only read.
    read_only: tuple[str, ...] = ()
    #: Links a caller may write: the link and the record types it may name.
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Links only read.
    read_only_links: tuple[str, ...] = ()
    #: What a creation needs, fields and links alike.
    required: tuple[str, ...] = ()
    #: What follows `/{path}/{id}` where the whole record is read and changed.
    tab: str = "/information"
    writable: bool = True
    creatable: bool = True
    updatable: bool = True
    deletable: bool = True
    #: `GET /{path}` lists them all; else only `listed_under` does.
    searchable: bool = True
    #: `GET /{path}` takes words to look for.
    worded: bool = True
    #: Where the words may be looked for, by the name a caller gives and BoondManager's own; empty, no choice.
    words_in: dict[str, str] = field(default_factory=dict)
    #: How a record of this name is looked for before another is created: `words_in`, and the field that holds it.
    alike: tuple[str, str] | None = None
    #: The record types `linked_to` may name in a search of all of them.
    belongs_to: tuple[str, ...] = ()
    #: What the route needs besides, always the same.
    fixed: dict[str, str] = field(default_factory=dict)
    #: `GET /{path}` answers one page; else everything.
    paged: bool = True
    #: `GET /{path}` narrows by manager and by agency.
    perimeter: bool = True
    #: It has a `/rights` route.
    has_rights: bool = True
    #: One is read by its id; else it is only listed.
    gettable: bool = True
    #: The tabs of other records that list these: the record type and the tab.
    listed_under: dict[str, str] = field(default_factory=dict)
    #: Those tabs hold them among the records the answer includes, not as its rows.
    in_included: bool = False
    #: The query parameters of a search on the state and on the type.
    state_filter: str | None = "states"
    type_filter: str | None = None
    #: The field that search on the type reads.
    type_field: str = "typeOf"
    #: The states a search takes, where they are words and not codes.
    state_words: tuple[str, ...] = ()
    #: The dates a search may be bounded on, the first when the caller names none.
    periods: tuple[str, ...] = ("updated", "created")
    #: A search of all of them takes a first and a last month.
    monthly: bool = False
    #: BoondManager's reference prefix: `CSOC12` in `keywords` keeps what belongs to company 12.
    reference: str | None = None
    #: The fields and links set at its creation only.
    creation_only: tuple[str, ...] = ()
    #: Those BoondManager does not take at its creation, only after.
    update_only: tuple[str, ...] = ()
    #: The type a creation is sent under, when it is not `wire`.
    created_as: str | None = None
    #: The link whose record completes the name of one that has none of its own.
    named_by: str | None = None
    #: This is a tab of another record type, under the same id.
    of: str | None = None
    #: The family that opens it.
    family: str | None = None
    #: What each family adds to it.
    extra: dict[str, Extra] = field(default_factory=dict)
    #: The `parentType` of a file attached to it.
    document_parent: str | None = None
    #: The names never served from it.
    locked: re.Pattern[str] = FORBIDDEN

    @property
    def readable(self) -> frozenset[str]:
        return frozenset((*self.fields, *self.read_only))

    @property
    def readable_links(self) -> frozenset[str]:
        return frozenset((*self.links, *self.read_only_links))

    def where(self, record_id: str) -> str:
        return f"/{self.path}/{record_id}{self.tab}"

    def opened_by(self, families: frozenset[str]) -> RecordType:
        """The type with what the opened families add to it."""
        added = [extra for name, extra in self.extra.items() if name in families]
        if not added and self.family is None:
            return self
        fields = dict(self.fields)
        for extra in added:
            fields.update(extra.fields)
        read_only = tuple(dict.fromkeys((*self.read_only, *(name for extra in added for name in extra.read_only))))
        periods = (*self.periods, *(name for extra in added for name in extra.periods))
        return replace(self, fields=fields, read_only=read_only, periods=periods, locked=NEVER)


def _kinds(**listed: str) -> dict[str, Kind]:
    """`text="a b"` is `{"a": "text", "b": "text"}`."""
    return {name: kind for kind, names in listed.items() for name in names.split()}


def _row(
    required: str, optional: str = "", *, echo: str = "", single: bool = False, blank: dict[str, Any] | None = None
) -> Rows:
    """`"startDate:day duration:number"`: the keys of a row, the required ones first. A listed row may carry the `id`
    BoondManager gave it, which a caller sends back to keep the same line."""
    keys = {} if single else {"id": TEXT}
    keys.update(part.partition(":")[::2] for part in f"{required} {optional}".split())
    needed = tuple(part.partition(":")[0] for part in required.split())
    return Rows(keys, needed, single, tuple(echo.split()), blank or {})


_DATES = ("creationDate", "updateDate")
_MONEY = ("currency", "currencyAgency", "exchangeRate", "exchangeRateAgency")
_OWNERS = {"mainManager": ("resource",), "agency": ("agency",), "pole": ("pole",)}
_CLIENT = {"company": ("company",), "contact": ("contact",)}
_PLACE = "address postcode town country subDivision"

#: The records an action may be logged on, then the people it may be logged on once `personnel_actions` is opened.
ACTION_PARENTS: Final = ("contact", "company", "opportunity", "project", "order", "invoice", "purchase")
PEOPLE: Final = ("candidate", "resource")
#: Those BoondManager documents for a new action: for a company, a contact of it, and `company`.
_ACTION_WRITTEN_ON: Final = ("contact", "opportunity", "project", "order", "invoice")
#: The records a flag may be put on.
FLAGGED: Final = (*ACTION_PARENTS, "product", "action", "positioning", *PEOPLE)

_REPORT_STATES = ("waitingForValidation", "validated", "rejected")
_NETWORKS = _row("network:text url:text")
_LINE = "delivery:link batch:link project:link"
_EXPENSE = f"numberOfKilometers:number amountIncludingTax:number {_LINE}"
_EXPENSES = _row("expenseType:reference periodicity:text netAmount:number", "agency:link")
_CONTRACT_EXPENSES = _row("expenseType:reference periodicity:text netAmount:number")
_ADVANTAGES = _row(
    "reference:integer",
    "frequency:text category:text participationQuota:number agencyQuota:number employeeQuota:number agency:link",
)
_INVOICED = _row(
    "amountExcludingTax:number quantity:number",
    "description:text invoiceRecordType:reference purchaseOrderLineReference:text taxRates:numbers taxes:numbers",
    blank={"description": "", "invoiceRecordType": None, "taxRates": [], "taxes": []},
)
_BOUGHT = _row(
    "amountExcludingTax:number",
    "description:text quantity:number taxRate:number taxRates:numbers totalAmountExcludingTax:number "
    "totalAmountIncludingTax:number totalDiscountExcludingTax:number purchaseOrderLineReference:text",
)
_EXTRA_COSTS = "turnoverExcludingTax:number costsExcludingTax:number typeOf:integer"
_UNTITLED = {"title": ""}
_SIMULATED = ("costsSimulatedExcludingTax", "marginSimulatedExcludingTax", "profitabilitySimulated")
_PRIVATE = Extra(
    {
        **_kinds(text=f"email2 email3 phone2 phone3 {_PLACE} informationComments", day="dateOfBirth"),
        "socialNetworks": _NETWORKS,
    },
)
_EVALUATED = Extra({**_PRIVATE.fields, "globalEvaluation": TEXT}, ("evaluations",))
#: Where the words of a search are looked for in people. BoondManager's own default is their files.
_PEOPLE_WORDS = {
    "last_name": "lastName", "first_name": "firstName", "full_name": "strictFullName", "emails": "emails",
    "phones": "phones", "title": "title", "skills": "titleSkills", "files": "resume",
}  # fmt: skip
_CIVIL = _kinds(
    text=f"placeOfBirth nationality {_PLACE} administrativeComments",
    code="situation",
    day="dateOfBirth",
)
_CV: dict[str, Kind] = {
    **_kinds(text="summary skills training", integer="experience", words="diplomas activityAreas expertiseAreas"),
    "languages": _row("language:text level:text"),
    "tools": _row("tool:text level:integer"),
    "references": _row(
        "",
        "title:text company:text location:text startMonth:text startYear:text endMonth:text endYear:text "
        "skills:text description:text startDate:day endDate:day",
        blank={"title": "", "description": ""},
    ),
}
#: An employee's references take these two only.
_EMPLOYEE_CV = _CV | {"references": _row("", "title:text description:text", blank={"title": "", "description": ""})}

TYPES: Final[dict[str, RecordType]] = {
    entry.name: entry
    for entry in (
        RecordType(
            "company", "companies", "company", ("name",),
            _kinds(
                text=f"name website phone1 fax {_PLACE} number expertiseArea informationComments vatNumber "
                "registrationNumber legalStatus registeredOffice apeCode",
                code="state", integer="staff", words="departments", reason="origin",
            ) | {"socialNetworks": _NETWORKS},
            _DATES, {**_OWNERS, "parentCompany": ("company",)}, ("subsidiaries",),
            required=("name",), reference="CSOC", document_parent="company", belongs_to=("company",),
            words_in={"name": "name", "phones": "phones", "emails": "emails"}, alike=("name", "name"),
        ),
        RecordType(
            "contact", "contacts", "contact", ("firstName", "lastName"),
            _kinds(
                text=f"firstName lastName email1 email2 email3 phone1 phone2 fax {_PLACE} department function "
                "informationComments",
                code="state civility", words="activityAreas tools typesOf", reason="origin",
            ) | {"socialNetworks": _NETWORKS},
            _DATES, {**_OWNERS, "company": ("company",)},
            required=("firstName", "lastName", "company"), reference="CCON", belongs_to=("contact", "company"),
            words_in={k: v for k, v in _PEOPLE_WORDS.items() if k not in ("title", "skills", "files")},
            alike=("last_name", "lastName"),
        ),
        RecordType(
            "opportunity", "opportunities", "opportunity", ("title",),
            _kinds(
                text="title reference criteria expertiseArea place", code="state typeOf", integer="duration",
                number="estimatesExcludingTax turnoverEstimatedExcludingTax weighting",
                boolean="isVisible forceWeighting",
                start="startDate", day="endDate closingDate answerDate", words="activityAreas tools",
                reason="origin stateReason",
            ),
            (*_DATES, *_MONEY, "mode", "turnoverWeightedExcludingTax", "numberOfActivePositionings"),
            {**_OWNERS, **_CLIENT, "hrManager": ("resource",)},
            required=("title",), state_filter="opportunityStates", type_filter="opportunityTypes", reference="AO",
            document_parent="opportunity", periods=("updated", "created", "started", "closingDate"),
            belongs_to=("opportunity", "company", "contact", "product", *PEOPLE),
            update_only=("criteria", "forceWeighting", "closingDate", "answerDate", "hrManager"),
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
            document_parent="project", periods=("updated", "created", "started", "stopped", "running", "closed"),
            creation_only=("opportunity", "intermediaryCompany", "intermediaryContact"),
            belongs_to=("project", "company", "contact", "opportunity", "delivery", "product", "resource"),
        ),
        RecordType(
            "order", "orders", "order", ("number", "reference"),
            _kinds(
                text="number reference language informationComments legals", code="state paymentMethod paymentTerm",
                number="turnoverOrderedExcludingTax",
                boolean="customerAgreement billingCapBlocked showCommentsOnPDF showProjectReferenceOnPDF "
                "showResourcesNameOnPDF showAverageDailyPriceOnPDF showNumberOfWorkingDaysOnPDF showBuyerReference "
                "showContractReference showPurchaseOrderLineReference groupDeliveries attachTimesheets "
                "attachSignedTimesheets",
                day="date startDate endDate", numbers="taxRates",
            ) | {
                "schedules": _row(
                    "date:day turnoverQuotaExcludingTax:number turnoverTermOfPaymentExcludingTax:number "
                    "forceTermOfPaymentExcludingTax:boolean", "title:text", blank=_UNTITLED,
                ),
            },
            (*_DATES, "typeOf", "turnoverInvoicedExcludingTax", "deltaInvoicedExcludingTax"),
            {"mainManager": ("resource",), "project": ("project",)},
            required=("number", "project"), reference="BDC", creation_only=("project",), document_parent="order",
            periods=("updated", "created", "period"), belongs_to=("order", "project", "company", "contact"),
        ),
        RecordType(
            "delivery", "deliveries", "delivery", ("title",),
            _kinds(
                text="title informationComments conditions", code="state typeOf", day="startDate endDate",
                number="averageDailyPriceExcludingTax numberOfDaysInvoicedOrQuantity numberOfDaysFree "
                "averageHourlyPriceExcludingTax weeklyWorkingHours subscriptionQuantityCharged "
                "subscriptionQuantityFree subscriptionPriceExcludingTax numberOfWorkingDays",
                boolean="forceAverageDailyPriceExcludingTax forceAverageHourlyPriceExcludingTax "
                "isTurnoverProductionIncluded",
            ),
            (*_DATES, "turnoverSimulatedExcludingTax", "occupationRate"),
            {"project": ("project",), "dependsOn": ("resource", "product")},
            required=("project", "dependsOn"), tab="", searchable=False, state_filter=None,
            creation_only=("project",), named_by="dependsOn", document_parent="delivery", reference="MIS",
            listed_under={"project": "deliveries-groupments", "resource": "deliveries-inactivities"},
            extra={"costs": Extra(
                {
                    **_kinds(number="averageDailyContractCost dailyExpenses monthlyExpenses"),
                    "expensesDetails": _EXPENSES, "advantageTypes": _ADVANTAGES,
                    "additionalTurnoverAndCosts": _row(
                        f"date:day state:boolean {_EXTRA_COSTS}", "title:text purchase:link", blank=_UNTITLED
                    ),
                },
                ("averageDailyCost", *_SIMULATED),
            )},
        ),
        RecordType(
            "positioning", "positionings", "positioning", (),
            _kinds(
                text="informationComments", code="state", day="startDate endDate", boolean="includedInSimulation",
                number="averageDailyPriceExcludingTax numberOfDaysInvoicedOrQuantity numberOfDaysFree "
                "subscriptionQuantityCharged subscriptionQuantityFree subscriptionPriceExcludingTax",
                reason="stateReason",
            ),
            (*_DATES, "turnoverSimulatedExcludingTax", "occupationRate"),
            {
                "opportunity": ("opportunity",), "project": ("project",),
                "dependsOn": ("resource", "candidate", "product"),
            },
            required=("opportunity", "dependsOn"), tab="", state_filter="positioningStates",
            creation_only=("opportunity",), named_by="dependsOn", document_parent="positioning",
            belongs_to=("opportunity", "company", "contact", "product", *PEOPLE),
            periods=("updated", "created", "running"),
            extra={"costs": Extra(
                {
                    **_kinds(number="averageDailyCost"),
                    "additionalTurnoverAndCosts": _row(_EXTRA_COSTS, "title:text", blank=_UNTITLED),
                },
                _SIMULATED,
            )},
        ),
        RecordType(
            "action", "actions", "action", ("title",),
            _kinds(
                text="title text location startTimezone endTimezone", code="typeOf", moment="startDate endDate",
            ),
            _DATES,
            {"mainManager": ("resource",), "company": ("company",), "dependsOn": (*_ACTION_WRITTEN_ON, *PEOPLE)},
            required=("typeOf", "dependsOn"), tab="", state_filter=None, type_filter="actionTypes",
            creation_only=("company", "dependsOn"), document_parent="action",
            belongs_to=("company", "contact", "opportunity", "project", "order", "invoice", *PEOPLE),
            periods=("started", "updated", "created"),
        ),
        RecordType(
            "product", "products", "product", ("name",),
            _kinds(
                text="name reference", code="state subscription", number="priceExcludingTax", numbers="taxRates",
            ),
            (*_DATES, *_MONEY, "priceIncludingTax"), dict(_OWNERS),
            required=("name", "mainManager", "agency"), state_filter="productStates", type_filter="productTypes",
            type_field="subscription", update_only=("taxRates",), belongs_to=("product",),
            reference="PROD", document_parent="product", periods=(),
        ),
        RecordType(
            "purchase", "purchases", "purchase", ("title",),
            _kinds(
                text="title reference number informationComments",
                code="state typeOf subscription paymentMethod paymentTerm", number="quantity amountExcludingTax "
                "reinvoiceRate reinvoiceAmountExcludingTax",
                day="date startDate endDate", numbers="taxRates", boolean="toReinvoice showInformationCommentsOnPDF",
            ),
            (*_DATES, *_MONEY, "amountIncludingTax", "totalAmountExcludingTax", "totalAmountIncludingTax",
             "engagedPaymentsAmountExcludingTax", "deltaExcludingTax"),
            {**_OWNERS, **_CLIENT, "project": ("project",), "delivery": ("delivery",)},
            required=("title",), state_filter="purchaseStates", type_filter="purchaseTypes", reference="ACH",
            creation_only=("project", "delivery"), document_parent="purchase",
            periods=("updated", "created", "subscription"),
            belongs_to=("purchase", "company", "contact", "project", "resource"),
        ),
        RecordType(
            "candidate", "candidates", "candidate", ("firstName", "lastName"),
            _kinds(
                text="title firstName lastName email1 phone1", code="state typeOf civility availability",
                boolean="isVisible", words="mobilityAreas", reason="source stateReason",
            ),
            (*_DATES, "numberOfActivePositionings"), {**_OWNERS, "hrManager": ("resource",)},
            required=("firstName", "lastName"), state_filter="candidateStates", type_filter="candidateTypes",
            reference="CAND", document_parent="candidate", extra={"private_data": _EVALUATED},
            words_in=_PEOPLE_WORDS, alike=("last_name", "lastName"), belongs_to=("candidate",),
            creation_only=("typeOf",),
            periods=("updated", "created", "available"),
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
            type_filter="resourceTypes", reference="COMP", document_parent="resource",
            extra={
                "private_data": _PRIVATE, "absences": Extra(periods=("idle", "absent")),
                "pay": Extra(periods=("hired", "left", "employed")),
            },
            words_in=_PEOPLE_WORDS, alike=("last_name", "lastName"), belongs_to=("resource",),
            update_only=("socialNetworks",), periods=("updated", "working", "available"),
        ),
        # A curriculum: a tab of the person, changed and never created.
        RecordType(
            "candidate_skills", "candidates", "candidate", (), dict(_CV), of="candidate", tab="/technical-data",
            creatable=False, deletable=False, searchable=False, document_parent="candidateResume",
        ),
        RecordType(
            "resource_skills", "resources", "resource", (), dict(_EMPLOYEE_CV), of="resource", tab="/technical-data",
            creatable=False, deletable=False, searchable=False, document_parent="resourceResume",
        ),
        RecordType(
            "candidate_administrative", "candidates", "candidate", (), dict(_CIVIL),
            ("typeOf", "currency", "currencyAgency"),
            {"providerContact": ("contact",), "providerCompany": ("company",)}, ("resource",),
            of="candidate", tab="/administrative", creatable=False, deletable=False, searchable=False,
            family="private_data", document_parent="candidate",
            extra={"pay": Extra(
                {
                    **_kinds(number="actualSalary actualAverageDailyCost", code="desiredContract"),
                    "desiredSalary": _row("min:number max:number", single=True),
                    "desiredAverageDailyCost": _row("min:number max:number", single=True),
                },
                ("contractAverageDailyProductionCost",),
            )},
        ),
        RecordType(
            "resource_administrative", "resources", "resource", (),
            dict(_CIVIL) | _kinds(text="reference", day="seniorityDate", boolean="forceSeniorityDate"),
            ("function", "originalSeniorityDate", "validitySeniorityDate"),
            {"providerContact": ("contact",), "providerCompany": ("company",)}, ("candidate",),
            of="resource", tab="/administrative", creatable=False, deletable=False, searchable=False,
            family="private_data", document_parent="resource",
        ),
        RecordType(
            "groupment", "groupments", "groupment", ("startDate",),
            _kinds(
                text="informationComments deliverable", day="startDate endDate", code="typeOf",
                number="averageDailyPriceExcludingTax numberOfDaysInvoicedOrQuantity envelopeAmountExcludingTax",
            ) | {
                "loadDistribution": one_of("manual", "proportional", "weighted"),
                "saleNature": one_of("notDefined", "timeAndMaterials", "fixedPrice"),
                "deliveries": _row("delivery:link weighting:number schedule:number"),
                "billingMilestones": _row(
                    "expectedDate:day amountExcludingTax:number state:text",
                    "title:text description:text reachedDate:day",
                    blank={"title": "", "description": "", "reachedDate": ""},
                ),
            },
            (*_DATES, "turnoverSimulatedExcludingTax", "numberOfDaysFree"), {"project": ("project",)},
            required=("project",), tab="", searchable=False, creation_only=("project",), named_by="project",
            listed_under={"project": "deliveries-groupments"}, document_parent="groupment",
            extra={"costs": Extra(_kinds(number="averageDailyCost"), _SIMULATED)},
        ),
        RecordType(
            "invoice", "invoices", "invoice", ("reference",),
            _kinds(
                text="reference nature informationComments buyerReference buyerAccountingReference contractReference "
                "vatexCode", code="state paymentMethod", number="discountRate",
                day="date startDate endDate expectedPaymentDate performedPaymentDate",
                boolean="forceExpectedPaymentDate isCreditNote showCommentsOnPDF",
            ) | {
                "invoiceRecords": _INVOICED,
                "invoicePayments": _row(
                    "createdAt:day amountIncludingTax:number", "comment:text", echo="bankingTransaction",
                    blank={"comment": ""},
                ),
            },
            (*_DATES, *_MONEY, "closed", "locked", "sendingState", "refuseReason", "errorNotes", "typeOf",
             "turnoverInvoicedExcludingTax", "turnoverInvoicedIncludingTax", "totalExcludingTax", "totalIncludingTax",
             "totalPayableIncludingTax"),
            {"order": ("order",), "parentInvoice": ("invoice",)},
            required=("order",), creation_only=("order", "parentInvoice", "isCreditNote"), reference="FACT",
            update_only=("informationComments", "vatexCode", "invoicePayments"), document_parent="invoice",
            belongs_to=("invoice", "order", "project", "company", "contact"),
            periods=("updated", "created", "period", "expectedPayment", "performedPayment"),
        ),
        RecordType(
            "provider_invoice", "provider-invoices", "providerinvoice", ("reference",),
            _kinds(
                text="reference vatNumber purchaseOrderReference buyerReference contractReference "
                "buyerAccountingReference", code="state paymentMethod",
                day="invoiceDate startDate endDate dueDate", number="amountExcludingTax amountIncludingTax",
                boolean="isCreditNote", reason="stateReason",
            ) | {"invoiceRecords": _BOUGHT},
            (*_DATES, *_MONEY, "paymentState", "paidDate"),
            {**_OWNERS, "resource": ("resource",), "providerCompany": ("company",), "providerContact": ("contact",)},
            required=("reference",), tab="", state_filter=None, document_parent="providerinvoice",
            creation_only=("resource",), periods=("invoiceDate", "invoicePeriod"), belongs_to=("resource",),
        ),
        RecordType(
            "payment", "payments", "payment", ("number",),
            _kinds(
                text="number informationComments", code="state paymentMethod", numbers="taxRates",
                day="date startDate endDate expectedDate performedDate", number="amountExcludingTax",
                boolean="forceExpectedDate",
            ),
            (*_DATES, "amountIncludingTax", "numberOfFiles"),
            {"purchase": ("purchase",)}, ("providerInvoice",), required=("purchase",), creation_only=("purchase",),
            tab="", state_filter="paymentStates", named_by="purchase", document_parent="payment",
            listed_under={"purchase": "payments"}, periods=("updated", "created", "expected", "performed", "billing"),
            belongs_to=("company", "contact", "project", "resource"),
        ),
        RecordType(
            "flag", "flags", "flag", ("name",), _kinds(text="name"), (), {"mainManager": ("resource",)},
            required=("name",), tab="", state_filter=None, worded=False, periods=(), has_rights=False,
        ),
        # What a person declares each month, and what waits for a decision.
        RecordType(
            "times_report", "times-reports", "timesreport", ("term",),
            _kinds(month="term", text="informationComments", number="workUnitRate") | {
                "regularTimes": _row(
                    "startDate:day duration:number row:integer workUnitType:reference", _LINE
                ),
                "exceptionalTimes": _row(
                    "startDate:moment endDate:moment workUnitType:reference",
                    f"description:text recovering:boolean {_LINE}", blank={"description": ""},
                ),
                "workplaceTimes": _row("startDate:day duration:number row:integer workplaceType:place"),
            },
            (*_DATES, "state", "closed"), {"resource": ("resource",), "agency": ("agency",)},
            ("expensesReport",), required=("term", "resource"), creation_only=("term", "resource", "agency"),
            tab="", monthly=True, state_filter="validationStates", state_words=_REPORT_STATES, periods=(),
            listed_under={"resource": "times-reports"}, named_by="resource", family="activity_reports",
            document_parent="timesReport",
        ),
        RecordType(
            "expenses_report", "expenses-reports", "expensesreport", ("term",),
            _kinds(month="term", text="informationComments", number="advance", boolean="paid") | {
                "ratePerKilometerType": _row("reference:integer amount:number", single=True),
                "actualExpenses": _row(
                    "startDate:day number:integer reinvoiced:boolean isKilometricExpense:boolean activityType:text "
                    "expenseType:reference",
                    f"title:text tax:number currency:integer exchangeRate:number {_EXPENSE}",
                    echo="guestResources guestResourcesManual guestContacts guestContactsManual guestCandidates "
                    "guestCandidatesManual",
                    blank=_UNTITLED,
                ),
                "fixedExpenses": _row(
                    "startDate:day row:integer isKilometricExpense:boolean activityType:text expenseType:reference",
                    _EXPENSE,
                ),
            },
            (*_DATES, "state", "closed", "currencyAgency", "exchangeRateAgency"),
            {"resource": ("resource",), "agency": ("agency",)}, ("timesReport",),
            required=("term", "resource"), creation_only=("term", "resource", "agency"), tab="", monthly=True,
            state_filter="validationStates", state_words=_REPORT_STATES, periods=(),
            listed_under={"resource": "expenses-reports"}, named_by="resource", family="activity_reports",
            document_parent="expensesReport",
        ),
        RecordType(
            "absences_report", "absences-reports", "absencesreport", ("creationDate",),
            _kinds(text="informationComments") | {
                "absencesPeriods": _row(
                    "startDate:day endDate:day duration:number workUnitType:reference", "title:text", blank=_UNTITLED
                ),
                "absencesQuestions": _row("question:text answer:boolean"),
            },
            (*_DATES, "state"), {"resource": ("resource",), "agency": ("agency",)},
            required=("resource",), creation_only=("resource", "agency"), tab="", monthly=True,
            state_filter="validationStates", state_words=_REPORT_STATES, periods=(),
            listed_under={"resource": "absences-reports"}, named_by="resource", family="absences",
            document_parent="absencesReport",
        ),
        RecordType(
            "inactivity", "inactivities", "inactivity", ("inactivityType",),
            _kinds(
                text="informationComments", day="startDate endDate",
                number="numberOfDaysInvoicedOrQuantity numberOfWorkingDays",
            ) | {"inactivityType": one_of("internal", "absence")},
            (*_DATES, "occupationRate"), {"resource": ("resource",), "contract": ("contract",)},
            required=("resource",), creation_only=("resource",), tab="", searchable=False, named_by="resource",
            listed_under={"resource": "deliveries-inactivities"}, family="absences", document_parent="inactivity",
            created_as="delivery",
            extra={"costs": Extra(
                {
                    **_kinds(number="averageDailyContractCost dailyExpenses monthlyExpenses"),
                    "expensesDetails": _EXPENSES,
                },
                ("averageDailyCost", "costsSimulatedExcludingTax"),
            )},
        ),
        RecordType(
            "absences_account", "absences-accounts", "absencesaccount", ("period", "year"), {},
            ("period", "year", "amountAcquired", "amountBeingAcquired", "amountAcquiredUsed", "amountAcquiredAsked",
             "amountBeingAcquiredUsed", "amountBeingAcquiredAsked", "deltaAcquiredUsed", "deltaAcquiredAsked",
             "comments", "workUnitType"),
            writable=False, searchable=False, gettable=False, listed_under={"resource": "absences-accounts"},
            family="absences",
        ),
        RecordType(
            "validation", "validations", "validation", ("date",), {}, ("date", "state", "reason", "nbAlerts"),
            {}, ("expectedValidator", "realValidator", "expectedBusinessUnit", "dependsOn"), tab="", writable=False,
            monthly=True, state_filter="validationStates", state_words=_REPORT_STATES, periods=(), has_rights=False,
            belongs_to=("resource",), family="activity_reports",
        ),
        RecordType(
            "contract", "contracts", "contract", ("startDate",),
            _kinds(
                code="typeOf employeeType workingTimeType", integer="grade",
                text="classification informationComments calendar",
                day="startDate endDate probationEndDate renewalProbationEndDate",
                number="numberOfHoursPerWeek probationState monthlySalary hourlySalary dailyExpenses monthlyExpenses "
                "contractAverageDailyProductionCost numberOfWorkingDays chargeFactor activityRate",
                boolean="forceHourlySalary forceContractAverageDailyProductionCost isPartialWorkTimeEvenOdd",
                words="partialWorkTimes",
            ) | {"expensesDetails": _CONTRACT_EXPENSES, "advantageTypes": _row("reference:integer")},
            (*_DATES, *_MONEY, "endReason", "contractAverageDailyCost"),
            {"dependsOn": ("resource",), "agency": ("agency",), "parentContract": ("contract",)}, ("childContract",),
            required=("dependsOn",), creation_only=("dependsOn", "agency", "parentContract"), tab="",
            searchable=False, listed_under={"resource": "administrative"}, in_included=True, named_by="dependsOn",
            family="pay", document_parent="contract", reference="CTR",
        ),
        RecordType(
            "advantage", "advantages", "advantage", ("date",),
            _kinds(
                day="date returnDate", number="quantity participationAmount agencyAmount employeeAmount",
                text="informationComments",
            ) | {
                "advantageType": _row(
                    "reference:integer frequency:text category:text participationQuota:number agencyQuota:number "
                    "employeeQuota:number", "name:text", single=True,
                ),
            },
            (*_DATES, *_MONEY, "costPaid", "costCharged", "closed"),
            {"resource": ("resource",), "contract": ("contract",), "project": ("project",),
             "delivery": ("delivery",)}, ("agency",),
            required=("advantageType", "resource"),
            creation_only=("advantageType", "resource", "contract", "project", "delivery"), tab="", searchable=False,
            listed_under={name: "advantages" for name in ("resource", "contract", "project", "delivery")},
            named_by="resource", family="pay",
        ),
        RecordType(
            "opportunity_simulation", "opportunities", "opportunity", (),
            _kinds(boolean="validateSimulation") | {
                "additionalTurnoverAndCosts": _row(_EXTRA_COSTS, "title:text", blank=_UNTITLED),
            },
            ("currency", "exchangeRate"), of="opportunity", tab="/simulation", creatable=False, deletable=False,
            searchable=False, family="costs",
        ),
        RecordType(
            "project_simulation", "projects", "project", (),
            {
                "productivityDisplay": one_of("delivery", "resource", "groupment"),
                "additionalTurnoverAndCosts": _row(
                    f"date:day state:boolean {_EXTRA_COSTS}", "title:text", blank=_UNTITLED
                ),
            },
            ("currency", "exchangeRate"), of="project", tab="/simulation", creatable=False, deletable=False,
            searchable=False, family="costs",
        ),
        # Read only: set up by an administrator in BoondManager, or kept by it.
        RecordType(
            "agency", "agencies", "agency", ("name",), {},
            ("name", "state", "town", "country", "email1", "phone1", "address", "postcode", "vatNumber",
             "registrationNumber", "legalStatus", "registeredOffice", "apeCode", "numberOfWorkingDays", "currency",
             "calendar"),
            tab="", writable=False, periods=(), paged=False, perimeter=False,
        ),
        RecordType(
            "pole", "poles", "pole", ("name",), {}, ("name", "state"), tab="", writable=False, periods=(), paged=False,
            has_rights=False, perimeter=False,
        ),
        RecordType(
            "business_unit", "business-units", "businessunit", ("name",), {},
            ("name", "numberOfManagers", "numberOfActiveManagers"), {}, ("includedManagers",), tab="",
            writable=False, state_filter=None, periods=(), paged=False, has_rights=False, perimeter=False,
        ),
        RecordType(
            "role", "roles", "role", ("name",), {},
            ("name", "typeOf", "numberOfAccounts", "numberOfActiveAccounts", "isSystem"), tab="", writable=False,
            state_filter=None, periods=(), has_rights=False, perimeter=False,
        ),
        RecordType(
            "attached_flag", "attached-flags", "attachedflag", (), {}, (), {}, ("flag",), tab="", writable=False,
            searchable=False, gettable=False, named_by="flag",
            listed_under={name: "attached-flags" for name in FLAGGED},
        ),
        RecordType(
            "task", "tasks", "task", (), {}, ("row", "state", "validatedAt"), tab="", writable=False,
            searchable=False, gettable=False,
            listed_under={
                name: "tasks" for name in (*ACTION_PARENTS, "product", "positioning", "payment", "delivery", *PEOPLE)
            },
        ),
        RecordType(
            "alert", "alerts", "alert", ("indicator",), {}, ("indicator", "module", "params"), tab="", writable=False,
            gettable=False, worded=False, state_filter=None, periods=(), paged=False, has_rights=False,
            perimeter=False,
        ),
        RecordType(
            "notification", "notifications", "notification", ("message",), {},
            ("message", "state", "creationDate", "category", "type"), {}, ("createdBy", "dependsOn"), tab="",
            writable=False, worded=False, state_filter=None, periods=(), has_rights=False,
            fixed={"category": "activity"}, perimeter=False,
        ),
        RecordType(
            "webhook", "webhooks", "webhook", ("name",), {}, ("name", "events"), {}, ("createdBy",), tab="",
            writable=False, worded=False, state_filter=None, periods=(), has_rights=False, family="accounts",
        ),
        RecordType(
            "account", "accounts", "account", ("firstName", "lastName"), {},
            ("firstName", "lastName", "login", "level", "typeOf", "subscription", "isOwner"), {},
            ("mainManager", "agency", "pole", "role"), tab="", writable=False, state_filter=None, periods=(),
            has_rights=False, belongs_to=("resource",),
            family="accounts",
        ),
        RecordType(
            "log", "logs", "log", ("text",), {}, ("creationDate", "typeOf", "action", "text", "auth", "front"), {},
            ("createdBy", "company", "dependsOn"), tab="", writable=False, state_filter=None, periods=("created",),
            has_rights=False, belongs_to=("company", "contact", "opportunity", "project", "order", "purchase"),
            family="accounts",
        ),
    )
}  # fmt: skip

#: What may be opened to writing, a type of a sensitive family only with that family.
WRITABLE: Final = tuple(name for name, entry in TYPES.items() if entry.writable)
#: The tabs that answer everything at once.
UNPAGED: Final = frozenset(
    {"deliveries-groupments", "attached-flags", "tasks", "absences-reports", "absences-accounts", "administrative"}
)
#: The tab that lists records of a closed family among the others, and the most it answers at once.
MIXED: Final = frozenset({"deliveries-inactivities"})
MIXED_PAGE: Final = 500
#: The types some records of which are left out while a family is closed: they are never counted.
PARTIAL: Final = frozenset({"action", "notification", "validation", "log"})
#: What a notification or the log may be about besides a record of this table, and that says nothing of a person.
NOT_PERSONAL: Final = frozenset({"global", "quotation"})
#: What a person sends for a decision.
REPORTS: Final = ("times_report", "expenses_report", "absences_report")
_BY_WIRE: Final = {entry.wire: entry for entry in TYPES.values() if entry.of is None}


def by_wire(wire: str) -> RecordType | None:
    """The record type of a JSON:API type, whatever its letter case (`providerInvoice`, `providerinvoice`)."""
    return _BY_WIRE.get(wire.lower())


def served(families: Iterable[str]) -> dict[str, RecordType]:
    """The table once these families are opened: their types, and what they add to the others."""
    opened = frozenset(families)
    return {
        name: entry.opened_by(opened) for name, entry in TYPES.items() if entry.family is None or entry.family in opened
    }


#: The dictionary lists a field's codes may come from, the first that exists; `{}` is the record type on the wire.
CODE_LISTS: Final[dict[str, tuple[str, ...]]] = {
    "state": ("state.{}",),
    "typeOf": ("typeOf.{}",),
    "subscription": ("typeOf.subscription",),
    "civility": ("civility",),
    "availability": ("availability",),
    "paymentMethod": ("paymentMethod",),
    "paymentTerm": ("paymentTerm",),
    "situation": ("situation",),
    "employeeType": ("typeOf.employee",),
    "workingTimeType": ("typeOf.workingTime",),
    "desiredContract": ("typeOf.contract",),
}
#: The kinds of report a validation is on: BoondManager's word, and the family that opens it.
VALIDATED: Final = {
    "timesReport": "activity_reports", "expensesReport": "activity_reports", "timesTracking": "activity_reports",
    "absencesReport": "absences",
}  # fmt: skip
#: Where a record type takes another's list: an opportunity's types are the projects'; an action's, its parents'.
CODE_LISTS_OF: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    ("opportunity", "typeOf"): ("typeOf.opportunity", "typeOf.project"),
}
