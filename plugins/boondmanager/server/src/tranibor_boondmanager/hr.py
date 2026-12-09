# SPDX-License-Identifier: Apache-2.0
"""What `hr-admin/hr-admin@1` takes from BoondManager's records, and nothing else (PROFILE.md, "The HR profile").

Two boundaries, both explicit, because BoondManager's records carry what this profile must never return:

- **A paid advantage** (`GET /resources/{id}/advantages`, one call per resource, measured in production) is read
  through `advantage_fields`: its type's NAME, date, quantity, amount paid and currency. Nothing else of the item
  leaves that function.
- **A contract** comes in `included` of `GET /resources/{id}/administrative`, which in production carries the
  contract's pay (`monthlySalary`, cost, charge factor). `contract_span` keeps its two dates and drops the rest
  on the spot, so no pay ever reaches a mapping.

Pure functions, shared by the `api` engine and the seeded fake, so both answer the same for the same data. Where
BoondManager has no honest equivalent the answer is an omission or `not_supported`, never a guess: no contract type
(its codes are a tenant's dictionary), no departure category (it is on the full contract, which carries pay), no
state of a pay variable (see `STATE`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from . import mapping
from .errors import BackendError
from .profile import money, number

Row = Mapping[str, Any]

PAY_KINDS = ("absence", "bonus", "allowance", "flat_fee", "bonus_advance", "overtime", "other")
PAY_STATES = ("draft", "validated", "exported")
MOVEMENT_KINDS = ("arrival", "departure")
BALANCE_KINDS = ("paid_leave", "time_off_in_lieu", "other")

#: BoondManager has no state on a paid advantage (hr-admin finding tranibor-agents#109 says the same of Lucca): the
#: profile still requires one, so every variable answers the most cautious value, `draft`, and a `state` filter is
#: `not_supported`. An agent must not read `draft` as "not final in BoondManager": it means "BoondManager does not say".
STATE = "draft"

# The name of an advantage type is the stable key (its `reference` is an agency's configuration number, the same
# integer means two things on two contracts: measured). Matched on the casefolded name, first rule wins.
_ADVANCE = re.compile(r"avance|acompte|advance")
_FLAT_FEE = re.compile(r"frais|expense")
_BONUS = re.compile(r"prime|bonus|variable|13e|13th|commission|gratification")
_OVERTIME = re.compile(r"overtime|supplémentaire|supplementaire")
_ALLOWANCE = re.compile(
    r"indemnit|allowance|titre|restaurant|repas|lunch|abonnement|transport|navigo|mutuelle|insurance|assurance|"
    r"mobilit|forfait|chèque|cheque|télétravail|teletravail|téléphone|telephone|health|dental"
)


def normalise_name(name: Any) -> str:
    return " ".join(str(name or "").casefold().split())


def classify(type_name: Any, overrides: Mapping[str, str]) -> str:
    """The profile's kind of a pay variable from its advantage type's NAME; the administrator's map wins.

    A heuristic on a tenant's own labels: what it does not recognise is `other`, never a guess. The map is
    `BOOND_PAY_KINDS` (`{"<type name, any case>": "<kind>"}`)."""
    name = normalise_name(type_name)
    if name in overrides:
        return overrides[name]
    for pattern, kind in (
        (_ADVANCE, "bonus_advance"),
        (_FLAT_FEE, "flat_fee"),
        (_OVERTIME, "overtime"),
        (_BONUS, "bonus"),
        (_ALLOWANCE, "allowance"),
    ):
        if pattern.search(name):
            return kind
    return "other"


def _number(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise BackendError(f"BoondManager answered a number this server cannot read: {value!r}") from None
    if not number.is_finite():
        raise BackendError(f"BoondManager answered a number this server cannot read: {value!r}")
    return number


def _written(amount: Decimal) -> str:
    """An amount as BoondManager wrote it: two decimals, more only when the value has them (nothing is rounded)."""
    return money(amount) if amount == amount.quantize(Decimal("0.01")) else format(amount, "f")


# ───────────────────────────── the two boundaries ─────────────────────────────


def advantage_fields(item: Mapping[str, Any]) -> dict[str, Any]:
    """The five things of a paid advantage this profile uses, out of a JSON:API item. Nothing else is read."""
    attributes = item.get("attributes") or {}
    kind = attributes.get("advantageType") or {}
    return {
        "id": str(item["id"]),
        "type_name": kind.get("name") if isinstance(kind, dict) else None,
        "date": mapping._day(attributes.get("date")),
        "quantity": attributes.get("quantity"),
        "cost_paid": attributes.get("costPaid"),
        "currency": attributes.get("currency"),
    }


def contract_span(item: Mapping[str, Any]) -> dict[str, str | None] | None:
    """A contract's two dates out of a JSON:API item, dropping everything else (its pay among it)."""
    attributes = item.get("attributes") or {}
    start = mapping._day(attributes.get("startDate"))
    if start is None:
        return None  # a contract that starts nowhere dates no movement
    return {"start": start, "end": mapping._day(attributes.get("endDate"))}


# ───────────────────────────── pay variables ─────────────────────────────


def pay_variable(owner: Row, advantage: Row, overrides: Mapping[str, str]) -> dict[str, Any] | None:
    """One paid advantage as a pay variable, or `None` when it has no date (it belongs to no period)."""
    day = advantage.get("date")
    if not day:
        return None
    out: dict[str, Any] = {
        "id": f"{owner['id']}:{advantage['id']}",
        "person": mapping.person_ref_of(owner, owner["id"]),
        "period": str(day)[:7],
        "kind": classify(advantage.get("type_name"), overrides),
        "state": STATE,
    }
    if label := mapping._text(advantage.get("type_name")):
        out["label"] = label
    quantity = _number(advantage.get("quantity"))
    paid = _number(advantage.get("cost_paid"))
    if quantity is not None:
        out["quantity"] = number(quantity)
        out["unit"] = "units"
    if paid is not None:
        out["amount"] = _written(paid)
        out["currency"] = mapping.currency(advantage.get("currency"))
        if quantity is None:
            out["unit"] = "currency"
    return out


def pay_variables(
    owners: Iterable[tuple[Row, Iterable[Row]]], period: str, kind: str | None, overrides: Mapping[str, str]
) -> list[dict[str, Any]]:
    """The variables of one month, by person name then date then id."""
    keyed: list[tuple[tuple[str, str, str, int, str], dict[str, Any]]] = []
    for owner, advantages in owners:
        for advantage in advantages:
            variable = pay_variable(owner, advantage, overrides)
            if variable is None or variable["period"] != period or (kind is not None and variable["kind"] != kind):
                continue
            ident = str(advantage["id"])
            order = (
                variable["person"]["name"].casefold(),
                str(owner["id"]),
                str(advantage["date"]),
                int(ident) if ident.isdigit() else 0,
                ident,
            )
            keyed.append((order, variable))
    return [variable for _, variable in sorted(keyed, key=lambda pair: pair[0])]


# ───────────────────────────── movements ─────────────────────────────


def employments(spans: Iterable[Mapping[str, str | None]]) -> list[tuple[str, str | None]]:
    """A person's contracts merged into employments: a contract that starts the day after (or before the end of)
    the previous one continues it. A contract with no end date is still running."""
    ordered = sorted(((s["start"] or "", s["end"]) for s in spans), key=lambda pair: pair[0])
    merged: list[tuple[str, str | None]] = []
    for start, end in ordered:
        if merged:
            last_start, last_end = merged[-1]
            if last_end is None or date.fromisoformat(start) <= date.fromisoformat(last_end) + timedelta(days=1):
                merged[-1] = (last_start, None if last_end is None or end is None else max(last_end, end))
                continue
        merged.append((start, end))
    return merged


def movements(owner: Row, spans: Iterable[Mapping[str, str | None]]) -> list[dict[str, Any]]:
    """The arrivals and departures of one person: an employment's first day, and its last when it has one."""
    out: list[dict[str, Any]] = []
    person = mapping.person_ref_of(owner, owner["id"])
    for start, end in employments(spans):
        out.append(
            {"id": f"{owner['id']}:arrival:{start}", "person": person, "kind": "arrival", "effective_date": start}
        )
        if end is not None:
            out.append(
                {"id": f"{owner['id']}:departure:{end}", "person": person, "kind": "departure", "effective_date": end}
            )
    return out


def select_movements(
    rows: Iterable[dict[str, Any]], kind: str | None, start: date | None, end: date | None
) -> list[dict[str, Any]]:
    """The movements of the kind and range asked, by date then id."""
    chosen = [
        m
        for m in rows
        if (kind is None or m["kind"] == kind)
        and (start is None or m["effective_date"] >= start.isoformat())
        and (end is None or m["effective_date"] <= end.isoformat())
    ]
    return sorted(chosen, key=lambda m: (m["effective_date"], m["id"]))
