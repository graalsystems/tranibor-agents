# SPDX-License-Identifier: Apache-2.0
"""BoondManager's own reporting: its indicators over a period, a simulation, a productivity or a plan.

Read only. Nearly every one gives a cost or a margin, and those that name employees say who is away or leaving: each
needs every family it shows. The figures are BoondManager's, never computed here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Final

from ..errors import Refused
from . import registry
from .records import MAX_PAGE_SIZE, Records, bare_id, bounded
from .registry import NEVER
from .values import check, clean, is_empty

#: The most companies, projects or employees BoondManager puts on a page of their indicators.
_MOST_EACH: Final = 10
_NARROWED: Final = {"company": "companies", "contact": "contacts", "project": "projects", "resource": "resources"}


@dataclass(frozen=True)
class Report:
    """`path` holds `{}` for a report on one record of `of`; the others are bounded by two days."""

    path: str
    says: str
    of: str | None = None
    #: What it may be narrowed to.
    narrowed_to: tuple[str, ...] = ()
    #: `reportingCategory`: the ones it takes, the first when the caller names none.
    categories: tuple[str, ...] = ()
    #: What the route needs besides, always the same.
    fixed: tuple[tuple[str, str], ...] = ()
    paged: bool = True
    #: The parameter that says how many records are on a page, at most ten; each has a row per indicator.
    each: str | None = None
    #: The families it shows, all needed.
    families: tuple[str, ...] = ("costs",)
    #: Its rows are indicators, chosen by the person in BoondManager: those of a closed family are left out.
    indicators: bool = False


#: The indicators of each family, by BoondManager's names for them (`averageSalary`, `numberOfHired`…).
_INDICATORS: Final = {
    "pay": re.compile(r"salar|hired|departure", re.IGNORECASE),
    "absences": re.compile(r"absence|leaves", re.IGNORECASE),
    "activity_reports": re.compile(r"(times|expenses)report", re.IGNORECASE),
    "personnel_actions": re.compile(r"actions\w*(resource|candidate)", re.IGNORECASE),
}


REPORTS: Final[dict[str, Report]] = {
    "synthesis": Report(
        "/reporting-synthesis",
        "the group's indicators, by category",
        categories=(
            "globalSynthesis",
            "commercialSynthesis",
            "humanResourcesSynthesis",
            "recruitmentSynthesis",
            "activityExpensesSynthesis",
            "billingSynthesis",
        ),
        fixed=(("period", "onePeriod"),),
        paged=False,
        indicators=True,
    ),
    "companies": Report(
        "/reporting-companies",
        "the indicators of each company",
        narrowed_to=("company",),
        each="maxCompanies",
        indicators=True,
    ),
    "projects": Report(
        "/reporting-projects",
        "the indicators of each project",
        narrowed_to=("project", "company", "contact", "resource"),
        each="maxProjects",
        indicators=True,
    ),
    "resources": Report(
        "/reporting-resources",
        "the indicators of each employee",
        narrowed_to=("resource", "project", "company", "contact"),
        categories=("showByResources",),
        fixed=(("period", "onePeriod"),),
        each="maxResources",
        families=("costs", "absences", "pay"),
        indicators=True,
    ),
    "production_plans": Report(
        "/reporting-production-plans",
        "who is on what, who is free and when, who leaves",
        narrowed_to=("project", "company", "contact"),
        families=("costs", "absences", "pay"),
    ),
    "absences_planning": Report(
        "/planning-absences", "who is away", fixed=(("period", "withAbsences"),), families=("absences",)
    ),
    "project_productivity": Report(
        "/projects/{}/productivity",
        "planned against produced, by delivery and by person",
        of="project",
        families=("costs", "activity_reports"),
    ),
    "purchase_simulation": Report("/purchases/{}/simulation", "ordered against paid", of="purchase"),
    "resource_plan": Report(
        "/apps/resource-planner/resources/{}",
        "an employee's planned days and days away",
        of="resource",
        families=("costs", "absences"),
    ),
    "project_plan": Report(
        "/apps/resource-planner/projects/{}",
        "a project's planned days, and the days away of those on it",
        of="project",
        families=("costs", "absences"),
    ),
}


class Reports:
    def __init__(self, records: Records) -> None:
        self.records = records

    async def run(
        self,
        report: str,
        date_from: str | None = None,
        date_to: str | None = None,
        record_id: str | None = None,
        category: str | None = None,
        only: list[str] | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        found = REPORTS.get(report)
        if found is None:
            raise Refused(f"`{report}` is not a report; they are {', '.join(REPORTS)}")
        for family in found.families:
            self.records.require(family)
        if not 1 <= page_size <= MAX_PAGE_SIZE or page < 1:
            raise Refused(f"`page` starts at 1 and `page_size` is 1 to {MAX_PAGE_SIZE}")
        params: dict[str, Any] = {}
        if found.of:
            if date_from or date_to or category or only:
                raise Refused(f"`{report}` takes `record_id` only")
            path = found.path.format(bare_id(record_id, "record_id"))
        else:
            if record_id:
                raise Refused(f"`{report}` takes no `record_id`: narrow it with `only`")
            path = found.path
            params = self._bounded_by(report, found, date_from, date_to, category, only)
            if found.each:
                page_size = min(page_size, _MOST_EACH)
                params.update({"page": page, found.each: page_size, "maxResults": 500})
            elif found.paged:
                params.update(page=page, maxResults=page_size)
        body = await self.records.client.get(path, params, missing_is=f"{found.of} {record_id}" if found.of else None)
        data = body.get("data")
        rows = [row for row in (data if isinstance(data, list) else [data]) if isinstance(row, dict)]
        names = {(str(i.get("type")), str(i.get("id"))): i for i in body.get("included") or [] if isinstance(i, dict)}
        closed = {entry.wire for name, entry in registry.TYPES.items() if name not in self.records.types}
        out: dict[str, Any] = {
            "report": report,
            "rows": [
                self._row(row, names, closed - {e.wire for e in self.records.types.values()})
                for row in rows
                if not (found.indicators and self._of_closed(row))
            ],
            "page": page,
        }
        totals = dict((body.get("meta") or {}).get("totals") or {})
        total = totals.pop("rows", None)
        figures = {
            name: value
            for name, value in clean(totals, NEVER).items()
            if not is_empty(value) and not self._closed_name(name)
        }
        if figures:
            out["totals"] = figures
        if found.indicators and (away := [name for name in _INDICATORS if name not in self.records.families]):
            out["note"] = f"indicators of {', '.join(away)} are left out, whether there are any or not: they are closed"
        if found.of or not found.paged:
            pass
        elif found.each:  # BoondManager counts rows, and a page is so many records
            shown = {str(self._subject(row) or row.get("id")) for row in rows}
            if len(shown) >= page_size:  # a full page: the next may be empty
                out["next_page"] = page + 1
        elif isinstance(total, int):
            out["total"] = total
            if page * page_size < total:
                out["next_page"] = page + 1
        elif len(rows) >= page_size:
            out["next_page"] = page + 1
        return bounded(out)

    def _closed_name(self, words: str) -> bool:
        return any(name not in self.records.families and named.search(words) for name, named in _INDICATORS.items())

    def _of_closed(self, row: dict[str, Any]) -> bool:
        """Whether a row is an indicator of a closed family; one that does not say what it is counts as such."""
        told = (row.get("attributes") or {}).get("scorecard")
        if is_empty(told):
            return any(name not in self.records.families for name in _INDICATORS)
        return self._closed_name(json.dumps(told))

    @staticmethod
    def _bounded_by(
        report: str,
        found: Report,
        date_from: str | None,
        date_to: str | None,
        category: str | None,
        only: list[str] | None,
    ) -> dict[str, Any]:
        for name, day in (("date_from", date_from), ("date_to", date_to)):
            if not day:
                raise Refused(f"`{report}` needs `date_from` and `date_to`")
            check(name, registry.DAY, day)
        params: dict[str, Any] = {"startDate": date_from, "endDate": date_to, **dict(found.fixed)}
        if category and category not in found.categories:
            raise Refused(f"the categories of `{report}` are {', '.join(found.categories) or 'none'}")
        if found.categories:
            params["reportingCategory"] = category or found.categories[0]
        for target in only or []:
            kind, _, record_id = target.partition("/")
            if kind not in found.narrowed_to:
                accepted = ", ".join(f'"{name}/12"' for name in found.narrowed_to) or "nothing"
                raise Refused(f"`{report}` is narrowed to {accepted}")
            params.setdefault(f"{_NARROWED[kind]}[]", []).append(bare_id(record_id, "only"))
        return params

    @staticmethod
    def _subject(row: dict[str, Any]) -> str | None:
        """The record an indicator is about."""
        held = ((row.get("relationships") or {}).get("dependsOn") or {}).get("data")
        return f"{held.get('type')} {held.get('id')}" if isinstance(held, dict) else None

    @staticmethod
    def _row(row: dict[str, Any], included: dict[tuple[str, str], dict[str, Any]], closed: set[str]) -> dict[str, Any]:
        """A row as BoondManager words it, without the rights it repeats, and with the names of what it points at
        when that is served."""
        attributes = row.get("attributes") or {}
        values = {
            name: value
            for name, value in attributes.items()
            if not name.startswith("can") and name != "thumbnail" and not is_empty(value)
        }
        out: dict[str, Any] = {"id": str(row.get("id", "")), **clean(values, NEVER)}
        links: dict[str, Any] = {}
        for name, relation in (row.get("relationships") or {}).items():
            data = relation.get("data") if isinstance(relation, dict) else None
            told = [
                _told(item, included)
                for item in (data if isinstance(data, list) else [data])
                if isinstance(item, dict) and str(item.get("type", "")).lower() not in closed
            ]
            if told:
                links[name] = told if isinstance(data, list) else told[0]
        if links:
            out["links"] = links
        return out


def _told(item: dict[str, Any], included: dict[tuple[str, str], dict[str, Any]]) -> str:
    """`Jane Roux (resource 1)`."""
    held = (included.get((str(item.get("type")), str(item.get("id")))) or {}).get("attributes") or {}
    words = [str(held[key]) for key in ("firstName", "lastName", "name", "title", "reference", "term") if held.get(key)]
    named = f"{item.get('type')} {item.get('id')}"
    return str(clean(f"{' '.join(words)} ({named})" if words else named))
