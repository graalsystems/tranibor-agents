# SPDX-License-Identifier: Apache-2.0
"""`crm/crm@1` on BoondManager's REST API: companies, contacts, opportunities and actions.

What was measured on a production tenant (2026-12-18, read only), and what this engine does with it:

- **Narrowing.** `keywords=CSOC<company>`, `CCON<contact>` and `AO<opportunity>` narrow contacts, opportunities and
  actions to one record's; `states[]` narrows companies and contacts, `opportunityStates[]` (not `states[]`)
  opportunities, `actionTypes[]` actions, and `period=created|started` with `startDate`/`endDate` a date range.
  Two codes of one filter add up. So a page is one call, and a listing never walks a whole table.
- **Search rows, not details.** A search row carries the state, the amounts and the related names (in `included`:
  the company, the contact, the account manager); the detail `/companies/{id}` has no state. A record is read from
  its search row (`keywords=CSOC<id>`...), the detail only to tell "does not exist" from "hidden", and for an
  opportunity's description.
- **Order.** `sort=name` orders companies, `sort=startDate&order=desc` actions, and opportunities come most recently
  created first by default. Contacts have no sort that holds: they come in BoondManager's own order.
- **Actions.** The table holds the actions of candidates and resources too; only those whose `dependsOn` is a contact
  or an opportunity are read (`crm.CRM_SUBJECTS`), filtered by `actionTypes[]` (the contact and opportunity kinds) and
  again on each row.
- **Writing an action** is `POST /actions` with a `dependsOn` relationship (required, the vendor answers 422 without
  it) and `DELETE /actions/{id}`. Neither was run against a production tenant: the request is the vendor's RAML and the
  shape a third-party server sends; the simulator replays it.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from .. import crm
from ..config import Settings
from ..errors import BackendError, Conflict, NotFound, NotSupported, Refused
from ..profile import Page
from ..rows import normalise_item
from .boond_client import PAGE_SIZE, BoondClient

Row = dict[str, Any]
#: The dictionary is the tenant's, read once an hour at most.
DICTIONARY_TTL_S = 3600.0
#: A listing that has to be filtered here reads at most this many pages of 500: beyond, the caller narrows it.
WALK_PAGES = 10
#: Where an activity's day is pinned when it has no time: noon, so no time zone moves it to another day.
_NOON = (12, 0, 0)
_TZ = ZoneInfo("Europe/Paris")
_REFERENCE = {"company": "CSOC", "contact": "CCON", "opportunity": "AO"}


class _Included:
    """The related records a search answered with (`included`), by type and id."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Row] = {}

    def add(self, body: dict[str, Any]) -> None:
        for item in body.get("included") or []:
            if isinstance(item, dict) and item.get("type") and item.get("id") is not None:
                self.rows[(str(item["type"]), str(item["id"]))] = normalise_item(item)

    def get(self, kind: str, identifier: Any) -> Row | None:
        return self.rows.get((kind, str(identifier))) if identifier is not None else None


def _keywords(**records: str | None) -> dict[str, Any]:
    refs = [f"{_REFERENCE[kind]}{value}" for kind, value in records.items() if value]
    return {"keywords": " ".join(refs)} if refs else {}


def _period(kind: str, start: date | None, end: date | None) -> dict[str, Any]:
    if start is None and end is None:
        return {}
    return {
        "period": kind,
        "startDate": (start or date(2000, 1, 1)).isoformat(),
        "endDate": (end or date(2100, 12, 31)).isoformat(),
    }


def _total(body: dict[str, Any], fallback: int) -> int:
    total = ((body.get("meta") or {}).get("totals") or {}).get("rows")
    return total if isinstance(total, int) else fallback


class ApiCrm:
    """The reads and the two writes of `crm/crm@1`, over the client the time-billing engine shares."""

    name = "api"

    def __init__(self, client: BoondClient, settings: Settings, clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.outcomes = dict(settings.opportunity_outcomes)
        self._clock = clock
        self._words: tuple[float, crm.Dictionary] | None = None

    # ── the tenant's words ────────────────────────────────────────────────────

    async def words(self) -> crm.Dictionary:
        now = self._clock()
        if self._words is None or now - self._words[0] > DICTIONARY_TTL_S:
            self._words = (now, crm.Dictionary.of(await self.client.get("/application/dictionary")))
        return self._words[1]

    # ── reading a search ─────────────────────────────────────────────────────

    async def _window(
        self, path: str, params: dict[str, Any], limit: int, offset: int
    ) -> tuple[list[Row], int, _Included]:
        """One page of a search that BoondManager filters and orders itself: one call, two when the offset is not
        on a page boundary of `limit`."""
        included = _Included()
        first = offset // limit + 1
        body = await self.client.get(path, {**params, "maxResults": limit, "page": first})
        included.add(body)
        items = list(body.get("data") or [])
        total = _total(body, len(items))
        skip = offset - (first - 1) * limit
        if skip and offset + limit <= total:
            more = await self.client.get(path, {**params, "maxResults": limit, "page": first + 1})
            included.add(more)
            items.extend(more.get("data") or [])
        rows = [normalise_item(item) for item in items[skip : skip + limit]]
        return rows, total, included

    async def _walk(self, path: str, params: dict[str, Any]) -> tuple[list[Row], _Included]:
        """Every row of a NARROWED search, with what it included; refused past `WALK_PAGES` pages."""
        included = _Included()
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, WALK_PAGES + 1):
            body = await self.client.get(path, {**params, "maxResults": PAGE_SIZE, "page": page})
            included.add(body)
            data = body.get("data") or []
            items.extend(i for i in data if str(i.get("id")) not in seen)
            seen.update(str(i.get("id")) for i in data)
            if not data or len(items) >= _total(body, len(items)) or len(data) < PAGE_SIZE:
                return [normalise_item(item) for item in items], included
        raise NotSupported(
            f"{path}: more than {WALK_PAGES * PAGE_SIZE} records match; narrow the search (a company, a date range)"
        )

    async def _search_row(self, path: str, kind: str, identifier: str) -> tuple[Row | None, _Included]:
        """A record's search row (`keywords=<prefix><id>`), which carries its state, amounts and related names."""
        rows, included = await self._walk(path, _keywords(**{kind: identifier}))
        return next((row for row in rows if str(row["id"]) == identifier), None), included

    # ── companies ─────────────────────────────────────────────────────────────

    async def list_companies(self, *, name: str | None, status_code: str | None, limit: int, offset: int) -> Page:
        words = await self.words()
        params: dict[str, Any] = {"states[]": [int(status_code)]} if status_code is not None else {}
        if name is None:
            rows, total, included = await self._window("/companies", {**params, "sort": "name"}, limit, offset)
        else:
            found, included = await self._walk("/companies", {**params, "keywords": name})
            wanted = name.casefold()
            matching = sorted(
                (r for r in found if wanted in str(r.get("name") or "").casefold()),
                key=lambda r: (str(r.get("name") or "").casefold(), str(r["id"])),
            )
            rows, total = matching[offset : offset + limit], len(matching)
        items = [crm.company(r, words, included.get("resource", r.get("main_manager_id"))) for r in rows]
        return Page(items, total, limit, offset)

    async def get_company(self, company_id: str) -> dict[str, Any]:
        words = await self.words()
        row, included = await self._search_row("/companies", "company", company_id)
        if row is None:
            body = await self.client.get(f"/companies/{company_id}", missing_is="company")
            row = normalise_item(body.get("data") or {})
            included.add(body)
        return crm.company(row, words, included.get("resource", row.get("main_manager_id")))

    # ── contacts ──────────────────────────────────────────────────────────────

    def _contact(self, row: Row, words: crm.Dictionary, included: _Included) -> dict[str, Any]:
        return crm.contact(
            row,
            words,
            included.get("company", row.get("company_id")),
            included.get("resource", row.get("main_manager_id")),
        )

    async def list_contacts(
        self,
        *,
        company_id: str | None,
        name: str | None,
        email: str | None,
        status_code: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        words = await self.words()
        params: dict[str, Any] = {"states[]": [int(status_code)]} if status_code is not None else {}
        if company_id is None and name is None and email is None:
            rows, total, included = await self._window("/contacts", params, limit, offset)
        else:
            if company_id is not None:
                params.update(_keywords(company=company_id))
            else:
                params["keywords"] = email if email is not None else name
            found, included = await self._walk("/contacts", params)
            if company_id is not None:
                found = [r for r in found if str(r.get("company_id")) == company_id]
            if name is not None:
                wanted = name.casefold()
                found = [
                    r
                    for r in found
                    if wanted in " ".join(str(r.get(k) or "") for k in ("first_name", "last_name")).casefold()
                ]
            if email is not None:
                found = [r for r in found if str(r.get("email1") or "").casefold() == email.casefold()]
            rows, total = found[offset : offset + limit], len(found)
        return Page([self._contact(r, words, included) for r in rows], total, limit, offset)

    async def get_contact(self, contact_id: str) -> dict[str, Any]:
        words = await self.words()
        row, included = await self._search_row("/contacts", "contact", contact_id)
        if row is None:
            body = await self.client.get(f"/contacts/{contact_id}", missing_is="contact")
            row = normalise_item(body.get("data") or {})
            included.add(body)
        return self._contact(row, words, included)

    # ── opportunities ─────────────────────────────────────────────────────────

    def _opportunity(self, row: Row, words: crm.Dictionary, included: _Included, **extra: Any) -> dict[str, Any]:
        return crm.opportunity(
            row,
            words,
            self.outcomes,
            included.get("company", row.get("company_id")),
            included.get("contact", row.get("contact_id")),
            included.get("resource", row.get("main_manager_id")),
            **extra,
        )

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
    ) -> Page:
        words = await self.words()
        params: dict[str, Any] = {**_keywords(company=company_id, contact=contact_id), **_period("created", start, end)}
        if outcome is not None:
            codes = crm.codes_with_outcome(self.outcomes, outcome, sorted(words.states.get("opportunity", {})))
            if not codes:
                return Page([], 0, limit, offset)  # no stage of this tenant means that outcome: nothing to read
            params["opportunityStates[]"] = codes
        rows, total, included = await self._window("/opportunities", params, limit, offset)
        return Page([self._opportunity(r, words, included) for r in rows], total, limit, offset)

    async def get_opportunity(self, opportunity_id: str) -> dict[str, Any]:
        words = await self.words()
        body = await self.client.get(f"/opportunities/{opportunity_id}", missing_is="opportunity")
        detail = normalise_item(body.get("data") or {})
        row, included = await self._search_row("/opportunities", "opportunity", opportunity_id)
        included.add(body)
        return self._opportunity(row or detail, words, included, description=detail.get("description"))

    # ── activities ────────────────────────────────────────────────────────────

    async def list_activity_types(self, *, about: str, limit: int, offset: int) -> Page:
        kinds = (await self.words()).all_action_types(about)
        return Page(kinds[offset : offset + limit], len(kinds), limit, offset)

    def _activity(self, row: Row, words: crm.Dictionary, included: _Included) -> dict[str, Any]:
        author = row.get("created_by_id") or row.get("main_manager_id")
        return crm.activity(
            row, words, included.get("company", row.get("company_id")), included.get("resource", author)
        )

    async def list_activities(
        self,
        *,
        scope: tuple[str, str],
        start: date | None,
        end: date | None,
        type_id: str | None,
        limit: int,
        offset: int,
    ) -> Page:
        words = await self.words()
        kinds = {kind: {n for n, _ in words.action_types.get(kind, [])} for kind in crm.CRM_SUBJECTS}
        allowed = set().union(*kinds.values())
        if type_id is not None and int(type_id) not in allowed:
            return Page([], 0, limit, offset)  # not a kind of the CRM: nothing of the CRM has it
        params: dict[str, Any] = {
            **_keywords(**{scope[0]: scope[1]}),
            **_period("started", start, end),
            "actionTypes[]": [int(type_id)] if type_id is not None else sorted(allowed),
            "sort": "startDate",
            "order": "desc",
        }
        found, included = await self._walk("/actions", params)
        rows = [r for r in found if crm.is_crm_action(r)]
        page = rows[offset : offset + limit]
        return Page([self._activity(r, words, included) for r in page], len(rows), limit, offset)

    # ── the write and its compensation ────────────────────────────────────────

    async def activity_of_action(self, about: str, about_id: str, action_key: str) -> dict[str, Any] | None:
        """The activity a governed action already logged on this record, found by the key its text carries."""
        words = await self.words()
        found, included = await self._walk(
            "/actions", {**_keywords(**{about: about_id}), "sort": "startDate", "order": "desc"}
        )
        for row in found:
            if crm.is_crm_action(row) and crm.marked_key(row.get("text")) == crm.key_digest(action_key):
                return self._activity(row, words, included)
        return None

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
    ) -> dict[str, Any]:
        words = await self.words()
        if int(type_id) not in {n for n, _ in words.action_types.get(about, [])}:
            known = ", ".join(f"{t['id']} ({t['label']})" for t in words.all_action_types(about))
            raise Refused(f"unknown_type: {type_id} is not a kind of activity on a {about} (known: {known})")
        path = "/contacts" if about == "contact" else "/opportunities"
        record, _ = await self._search_row(path, about, about_id)
        if record is None:
            body = await self.client.get(f"{path}/{about_id}", missing_is=about)
            record = normalise_item(body.get("data") or {})
        stamp = datetime(day.year, day.month, day.day, *_NOON, tzinfo=_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")
        attributes: dict[str, Any] = {
            "typeOf": int(type_id),
            "startDate": stamp,
            "text": f"{text}\n\n{crm.marker_line(action_key)}",
        }
        if title:
            attributes["title"] = title
        relationships: dict[str, Any] = {"dependsOn": {"data": {"id": about_id, "type": about}}}
        if about == "contact" and record.get("company_id") is not None:
            relationships["company"] = {"data": {"id": str(record["company_id"]), "type": "company"}}
        body = await self.client.request(
            "POST",
            "/actions",
            json_body={"data": {"type": "action", "attributes": attributes, "relationships": relationships}},
        )
        data = body.get("data")
        created = data[0] if isinstance(data, list) and data else data
        if not isinstance(created, dict) or created.get("id") is None:
            raise BackendError("BoondManager created no action it could name: nothing to return; look in the CRM")
        activity_id = str(created["id"])
        try:
            detail = await self.client.get(f"/actions/{activity_id}", missing_is="activity")
        except Exception:
            # Logged, but not readable back: take it back rather than leave an activity the platform cannot name.
            with contextlib.suppress(Exception):
                await self.client.request("DELETE", f"/actions/{activity_id}")
            raise
        included = _Included()
        included.add(detail)
        row = normalise_item(detail.get("data") or {})
        return self._activity(row, words, included)

    async def delete_activity(self, activity_id: str) -> dict[str, Any]:
        try:
            body = await self.client.get(f"/actions/{activity_id}", missing_is="activity")
        except NotFound:
            return {"activity_id": activity_id, "deleted": False}
        row = normalise_item(body.get("data") or {})
        if not crm.is_crm_action(row) or crm.marked_key(row.get("text")) is None:
            raise Conflict(
                f"not_logged_here: activity {activity_id} was logged by a person in BoondManager, not by this "
                "platform; nothing was deleted"
            )
        await self.client.request("DELETE", f"/actions/{activity_id}")
        return {"activity_id": activity_id, "deleted": True}
