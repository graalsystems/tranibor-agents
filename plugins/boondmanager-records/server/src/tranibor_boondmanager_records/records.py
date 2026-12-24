# SPDX-License-Identifier: Apache-2.0
"""The reads and the governed writes, over any client that answers BoondManager's REST API.

A change states what it replaces. `update_records` reads each record just before it writes it, and writes only when
every field to replace still holds the value the caller gave in `was`: a value somebody changed in between, or one the
caller never read, is a `conflict` and that record is left alone. The answer gives the value before and after, so a
change is undone by the opposite one.

A preview (`preview_*`) does the reads and the checks of its write and sends nothing: it is what the platform shows
the person on the approval card.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Final

from . import registry
from .client import caller
from .dictionary import Dictionary, DictionaryCache
from .errors import BackendError, BoondError, Conflict, NotFound, RateLimited, Refused, Unanswered
from .registry import TYPES, RecordType
from .values import check, clean, expected, is_empty, mask, same

#: The most records one call changes: one approval, and a card a person can still read.
MAX_CHANGES: Final = 50
MAX_PAGE_SIZE: Final = 100
#: BoondManager's own ceiling on a page of actions.
MAX_ACTIONS: Final = 100
#: An answer above this is refused with what to do, rather than cut by the platform (64 KiB).
MAX_ANSWER_BYTES: Final = 56_000
#: Records read and written at the same time by one call.
PARALLEL: Final = 4
_ID = re.compile(r"[1-9]\d{0,11}")

UPDATED, UNCHANGED, FAILED = "updated", "unchanged", "failed"


def _type(name: str) -> RecordType:
    entry = TYPES.get(name)
    if entry is None:
        raise Refused(f"`{name}` is not a record type; the types are {', '.join(TYPES)}")
    return entry


def _id(value: Any, what: str = "id") -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise Refused(f'`{what}` must be a BoondManager id, digits in a text, such as "12"')
    return value


def _target(name: str, value: Any, accepted: tuple[str, ...]) -> tuple[RecordType, str]:
    """The record a link names: `"12"`, or `"contact/12"` where the link takes several types."""
    if not isinstance(value, str):
        raise Refused(f"`{name}` must be {_link_form(accepted)}")
    kind, slash, record_id = value.rpartition("/")
    if not slash and len(accepted) == 1:
        kind = accepted[0]
    if kind not in accepted or not _ID.fullmatch(record_id):
        raise Refused(f"`{name}` must be {_link_form(accepted)}")
    return TYPES[kind], record_id


def _link_form(accepted: tuple[str, ...]) -> str:
    if len(accepted) == 1:
        return f'the id of a {accepted[0]}, such as "12"'
    return f'a record type and an id, such as "{accepted[0]}/12" ({", ".join(accepted)})'


def _reference(data: Any) -> tuple[RecordType, str] | None:
    """`{"id", "type"}` of a relationship as a record this server serves."""
    if not isinstance(data, dict) or not data.get("id"):
        return None
    entry = registry.by_wire(str(data.get("type", "")))
    return (entry, str(data["id"])) if entry else None


def _link_value(entry: RecordType, name: str, reference: tuple[RecordType, str] | None) -> str:
    """A link as a caller writes it, empty when there is none."""
    if reference is None:
        return ""
    target, record_id = reference
    return record_id if len(entry.links.get(name, ())) == 1 else f"{target.name}/{record_id}"


def _words(entry: RecordType, attributes: dict[str, Any]) -> str:
    return mask(" ".join(str(attributes[t]).strip() for t in entry.titles if attributes.get(t)))


class Record:
    """One record as BoondManager answered it, seen through the registry."""

    def __init__(self, entry: RecordType, data: dict[str, Any], names: dict[tuple[str, str], str]) -> None:
        self.entry = entry
        self.id = str(data.get("id", ""))
        attributes = data.get("attributes")
        relationships = data.get("relationships")
        self.attributes: dict[str, Any] = attributes if isinstance(attributes, dict) else {}
        self.relationships: dict[str, Any] = relationships if isinstance(relationships, dict) else {}
        self.names = names
        self.name = _words(entry, self.attributes)

    @property
    def title(self) -> str:
        """How a person recognises it: `Northwind (company 12)`."""
        return f"{self.name or 'unnamed'} ({self.entry.name} {self.id})"

    def link(self, name: str) -> tuple[RecordType, str] | None:
        relation = self.relationships.get(name)
        return _reference(relation.get("data")) if isinstance(relation, dict) else None

    def value(self, name: str) -> Any:
        """A field or a link, as a caller reads and writes it."""
        if name in self.entry.links:
            return _link_value(self.entry, name, self.link(name))
        return self.attributes.get(name)

    def shown(self, words: Dictionary, only: Iterable[str] | None = None) -> dict[str, Any]:
        """The record as a tool answers it: what the registry serves and is not empty, codes with their label."""
        keep = None if only is None else set(only)
        fields: dict[str, Any] = {}
        labels: dict[str, str] = {}
        for name in sorted(self.entry.readable):
            value = self.attributes.get(name)
            if (keep is not None and name not in keep) or is_empty(value):
                continue
            fields[name] = clean(value)
            if (label := words.label(self.entry.name, name, value)) is not None:
                labels[name] = mask(label)
        links: dict[str, Any] = {}
        for name in sorted(self.entry.readable_links):
            if keep is not None and name not in keep:
                continue
            if found := self._links(name):
                links[name] = found
        out: dict[str, Any] = {"id": self.id, "name": self.name, "fields": fields}
        if labels:
            out["labels"] = labels
        if links:
            out["links"] = links
        return out

    def _links(self, name: str) -> dict[str, str] | list[dict[str, str]] | None:
        relation = self.relationships.get(name)
        data = relation.get("data") if isinstance(relation, dict) else None
        if isinstance(data, list):
            return [self._named(found) for item in data if (found := _reference(item))]
        found = _reference(data)
        return self._named(found) if found else None

    def _named(self, reference: tuple[RecordType, str]) -> dict[str, str]:
        entry, record_id = reference
        out = {"record_type": entry.name, "id": record_id}
        if name := self.names.get((entry.name, record_id)):
            out["name"] = name
        return out

    def withheld(self) -> list[str]:
        """The names BoondManager answered and this server does not serve (values are never quoted)."""
        served = self.entry.readable
        return sorted(
            name
            for name, value in self.attributes.items()
            if name not in served and not is_empty(value) and not name.startswith("can") and name != "thumbnail"
        )


def _included(body: dict[str, Any]) -> dict[tuple[str, str], str]:
    names: dict[tuple[str, str], str] = {}
    for item in body.get("included") or []:
        found = _reference(item)
        if found and isinstance(item.get("attributes"), dict):
            names[(found[0].name, found[1])] = _words(found[0], item["attributes"])
    return names


class Records:
    def __init__(self, client: Any, *, writable: Iterable[str] = (), allow_delete: bool = False) -> None:
        self.client = client
        self.writable = frozenset(writable)
        self.allow_delete = allow_delete
        self.dictionary = DictionaryCache(client)

    # ─────────────────────────── what there is ───────────────────────────

    def describe(self, record_type: str | None = None) -> dict[str, Any]:
        """The types, or one type's fields. No call to BoondManager."""
        if record_type is None:
            return {"record_types": [self._summary(entry) for entry in TYPES.values()]}
        entry = _type(record_type)
        return {
            **self._summary(entry),
            "fields": [
                {"name": name, "value": expected(kind), "required": name in entry.required}
                for name, kind in entry.fields.items()
            ],
            "links": [
                {
                    "name": name,
                    "value": _link_form(accepted),
                    "required": name in entry.required,
                    "set_at_creation_only": name in entry.creation_only,
                }
                for name, accepted in entry.links.items()
            ],
            "read_only": sorted((*entry.read_only, *entry.read_only_links)),
        }

    def _summary(self, entry: RecordType) -> dict[str, Any]:
        opened = entry.name in self.writable
        return {
            "record_type": entry.name,
            "search": "by its project only" if entry.name == "delivery" else entry.searchable,
            "create_and_update": opened,
            "delete": opened and self.allow_delete,
        }

    async def words(self, name: str | None = None) -> dict[str, Any]:
        """The tenant's lists of codes: their names, or one list's codes."""
        self.client.require_member()  # the lists are kept an hour: a call for no one gets none of them
        lists = (await self.dictionary.get()).lists
        if name is None:
            return {"lists": sorted(lists)}
        if name not in lists:
            raise NotFound(f"no list `{name}` in the dictionary; call get_dictionary without a name for the lists")
        return {"list": name, "codes": [{"code": code, "label": mask(text)} for code, text in lists[name].items()]}

    # ─────────────────────────── reads ───────────────────────────

    async def search(
        self,
        record_type: str,
        keywords: str | None = None,
        linked_to: str | None = None,
        states: list[int] | None = None,
        types: list[int] | None = None,
        manager_id: str | None = None,
        agency_id: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        fields: list[str] | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        entry = _type(record_type)
        if not 1 <= page_size <= MAX_PAGE_SIZE or page < 1:
            raise Refused(f"`page` starts at 1 and `page_size` is 1 to {MAX_PAGE_SIZE}")
        self._known_fields(entry, fields)
        words = await self.dictionary.get()
        path = f"/{entry.path}"
        params: dict[str, Any] = {"page": page, "maxResults": page_size}
        terms = [keywords.strip()] if keywords and keywords.strip() else []
        if entry.name == "delivery":
            if not linked_to or not linked_to.startswith("project/") or terms or states or types:
                raise Refused('deliveries are listed for one project and take no filter: `linked_to` "project/12"')
            path, params = f"/projects/{_id(linked_to[8:], 'linked_to')}/deliveries-groupments", {}
        elif entry.name == "action" and (linked_to or "").partition("/")[0] not in registry.ACTION_PARENTS:
            raise Refused(
                'actions are listed for one record: give `linked_to`, such as "company/12" '
                f"({', '.join(registry.ACTION_PARENTS)}); those of a person are not served"
            )
        elif linked_to:
            terms.append(self._belongs_to(linked_to))
        if terms:
            params["keywords"] = " ".join(terms)
        for given, name, listed in ((states, entry.state_filter, "state"), (types, entry.type_filter, "typeOf")):
            if given:
                if name is None:
                    raise Refused(f"a {entry.name} is not searched by {'state' if listed == 'state' else 'type'}")
                for code in given:
                    self._known_code(words, entry, listed, code)
                params[f"{name}[]"] = given
        if manager_id:
            params["perimeterManagers[]"] = [_id(manager_id, "manager_id")]
        if agency_id:
            params["perimeterAgencies[]"] = [_id(agency_id, "agency_id")]
        if updated_from or updated_to:
            for name, day in (("updated_from", updated_from), ("updated_to", updated_to)):
                check(name, registry.DAY, day or "")
            params.update(period="updated", startDate=updated_from or "2000-01-01", endDate=updated_to or "2100-12-31")
        body = await self.client.get(path, params, missing_is=linked_to or None)
        records = self._records(entry, body)
        self._narrowed(records, states, types, manager_id, agency_id)
        total = ((body.get("meta") or {}).get("totals") or {}).get("rows")
        kept = [r for r in records if not self._personnel(r)]
        out: dict[str, Any] = {
            "record_type": entry.name,
            "records": [r.shown(words, fields) for r in kept],
            "total": total if isinstance(total, int) else len(records),
            "page": page,
        }
        if entry.name != "delivery" and page * page_size < out["total"]:
            out["next_page"] = page + 1
        if len(kept) < len(records):
            out["left_out"] = f"{len(records) - len(kept)} action(s) on a person, which this server does not serve"
        return _bounded(out)

    @staticmethod
    def _belongs_to(linked_to: str) -> str:
        kind, _, record_id = linked_to.partition("/")
        entry = TYPES.get(kind)
        if entry is None or entry.reference is None or not _ID.fullmatch(record_id):
            kinds = ", ".join(name for name, e in TYPES.items() if e.reference)
            raise Refused(f'`linked_to` must be a record type and an id, such as "company/12" ({kinds})')
        return f"{entry.reference}{record_id}"

    @staticmethod
    def _known_fields(entry: RecordType, fields: list[str] | None) -> None:
        unknown = sorted(set(fields or ()) - entry.readable - entry.readable_links)
        if unknown:
            raise Refused(f"a {entry.name} has no field {', '.join(unknown)} here; see describe_record_types")

    def _records(self, entry: RecordType, body: dict[str, Any]) -> list[Record]:
        names = _included(body)
        rows = [row for row in body.get("data") or [] if isinstance(row, dict)]
        if entry.name == "delivery":  # the project's tab lists groupments among its deliveries
            rows = [row for row in rows if str(row.get("type", "")).lower() == entry.wire]
        return [Record(entry, row, names) for row in rows]

    @staticmethod
    def _narrowed(
        records: list[Record],
        states: list[int] | None,
        types: list[int] | None,
        manager_id: str | None,
        agency_id: str | None,
    ) -> None:
        """BoondManager ignores a filter it does not take and answers the whole table: never pass that off."""
        for record in records:
            wrong = (
                (states and record.attributes.get("state") not in states)
                or (types and record.attributes.get("typeOf") not in types)
                or (manager_id and (found := record.link("mainManager")) and found[1] != manager_id)
                or (agency_id and (found := record.link("agency")) and found[1] != agency_id)
            )
            if wrong:
                raise BackendError(
                    f"BoondManager answered {record.title}, which the filter excludes: it ignored the filter, so "
                    "this list would be wrong. Search without it"
                )

    @staticmethod
    def _personnel(record: Record) -> bool:
        """An action on a candidate or an employee: a personnel note, never served."""
        if record.entry.name != "action":
            return False
        parent = record.link("dependsOn")
        return parent is None or parent[0].name not in registry.ACTION_PARENTS

    async def get(self, record_type: str, record_id: str) -> dict[str, Any]:
        record = await self._read(_type(record_type), _id(record_id))
        out = {"record_type": record.entry.name, **record.shown(await self.dictionary.get())}
        if withheld := record.withheld():
            out["withheld"] = withheld
        return _bounded(out)

    async def _read(self, entry: RecordType, record_id: str) -> Record:
        body = await self.client.get(entry.where(record_id), missing_is=f"{entry.name} {record_id}")
        data = body.get("data")
        if not isinstance(data, dict) or str(data.get("id")) != record_id:
            raise BackendError(f"BoondManager did not answer the {entry.name} {record_id} it was asked for")
        record = Record(entry, data, _included(body))
        if self._personnel(record):
            raise Refused(f"action {record_id} is on a person: personnel notes are not served")
        return record

    # ─────────────────────────── writes: what is checked before any call ───────────────────────────

    def _opened(self, record_type: str) -> RecordType:
        entry = _type(record_type)
        if not entry.writable:
            raise Refused(f"a {entry.name} is read only here")
        if entry.name not in self.writable:
            raise Refused(
                f"the administrator of this connector has not opened the {entry.name} records to writing "
                "(`writable_record_types`)"
            )
        return entry

    @staticmethod
    def _known_code(words: Dictionary, entry: RecordType, name: str, value: Any) -> None:
        codes = words.codes(entry.name, name)
        if codes is not None and value not in codes:
            listed = ", ".join(f"{code} {mask(text)}" for code, text in list(codes.items())[:40])
            raise Refused(f"{value!r} is not a `{name}` of a {entry.name}; the codes are {listed}")

    def _checked(self, words: Dictionary, entry: RecordType, given: Any, *, creating: bool) -> dict[str, Any]:
        """The fields and links of a write, each known, writable and of its kind."""
        if not isinstance(given, dict) or not given:
            raise Refused("give at least one field, as an object of field name to value")
        for name, value in given.items():
            if name in entry.links:
                if not creating and name in entry.creation_only:
                    raise Refused(f"`{name}` of a {entry.name} is set when it is created and does not change after")
                if value == "" and name not in entry.required:
                    continue
                _target(name, value, entry.links[name])
            elif name in entry.fields:
                check(name, entry.fields[name], value)
                if entry.fields[name] == registry.CODE:
                    self._known_code(words, entry, name, value)
                if name in entry.required and is_empty(value):
                    raise Refused(f"`{name}` of a {entry.name} cannot be empty")
            else:
                reason = "is read only" if name in entry.readable | entry.readable_links else "is not served here"
                raise Refused(f"`{name}` of a {entry.name} {reason}; describe_record_types lists what may be written")
        if creating and (missing := [name for name in entry.required if is_empty(given.get(name))]):
            raise Refused(f"a {entry.name} needs {', '.join(missing)}")
        return given

    @staticmethod
    def _body(entry: RecordType, values: dict[str, Any], record_id: str | None = None) -> dict[str, Any]:
        """The JSON:API body: attributes and relationships, nothing the caller did not ask for."""
        data: dict[str, Any] = {"type": entry.wire}
        if record_id is not None:
            data["id"] = record_id
        data["attributes"] = {name: value for name, value in values.items() if name in entry.fields}
        relationships: dict[str, Any] = {}
        for name, value in values.items():
            if name in entry.links:
                target = _target(name, value, entry.links[name]) if value else None
                relationships[name] = {"data": {"id": target[1], "type": target[0].wire} if target else None}
        if relationships:
            data["relationships"] = relationships
        return {"data": data}

    # ─────────────────────────── create ───────────────────────────

    async def preview_create(self, record_type: str, fields: dict[str, Any]) -> dict[str, Any]:
        entry = self._opened(record_type)
        words = await self.dictionary.get()
        values = self._checked(words, entry, fields, creating=True)
        names = await self._names(entry, [values])
        out: dict[str, Any] = {"creates": entry.name}
        out.update({name: _readable(words, entry, name, value, names) for name, value in values.items()})
        title = _words(entry, values)
        if title and entry.searchable and entry.name != "action":
            body = await self.client.get(f"/{entry.path}", {"keywords": title, "page": 1, "maxResults": 5})
            alike = [r.title for r in self._records(entry, body) if r.name.casefold() == title.casefold()]
            out["already_there_under_this_name"] = alike or "none found"
        return _cleaned(out)

    async def create(self, record_type: str, fields: dict[str, Any]) -> dict[str, Any]:
        entry = self._opened(record_type)
        values = self._checked(await self.dictionary.get(), entry, fields, creating=True)
        try:
            body = await self.client.request("POST", f"/{entry.path}", json_body=self._body(entry, values))
        except Unanswered as error:
            raise Unanswered(
                f"{_bare(error)}; the {entry.name} may have been created: search for it before proposing it again"
            ) from error
        data = body.get("data")
        if not isinstance(data, dict) or not data.get("id"):
            raise BackendError(f"BoondManager answered no id for the {entry.name}: search for it before trying again")
        record = Record(entry, data, _included(body))
        out: dict[str, Any] = {"status": "created", "record_type": entry.name, "id": record.id, "name": record.name}
        if lost := _not_kept(record, values):
            out["not_kept"] = lost
        return out

    # ─────────────────────────── update ───────────────────────────

    async def preview_update(self, record_type: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        entry = self._opened(record_type)
        words = await self.dictionary.get()
        planned = self._plan(words, entry, changes)
        self._affordable(len(planned))
        targets = await self._names(entry, [change["set"] for change in planned])

        async def one(change: dict[str, Any]) -> dict[str, Any]:
            record = await self._read(entry, change["id"])
            before = self._difference(record, change)
            row: dict[str, Any] = {"record": record.title}
            for name, was in before.items():
                old = _readable(words, entry, name, was, record.names)
                row[name] = f"{old} → {_readable(words, entry, name, change['set'][name], targets)}"
            if not before:
                row["note"] = "already so, nothing to change"
            return row

        rows = await _each(planned, one, lambda change, error: {"record": f"{entry.name} {change['id']}", **error})
        problems = sum("problem" in row for row in rows)
        out: dict[str, Any] = {"changes": rows}
        if problems:
            out["will_not_be_changed"] = f"{problems} of {len(rows)}"
        return _cleaned(out)

    async def update(self, record_type: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        entry = self._opened(record_type)
        planned = self._plan(await self.dictionary.get(), entry, changes)
        self._affordable(2 * len(planned))

        async def one(change: dict[str, Any]) -> dict[str, Any]:
            record = await self._read(entry, change["id"])
            before = self._difference(record, change)
            row: dict[str, Any] = {"id": record.id, "name": record.name}
            if not before:
                return {**row, "status": UNCHANGED}
            after = {name: change["set"][name] for name in before}
            body = await self.client.request(
                "PUT",
                entry.where(record.id),
                json_body=self._body(entry, after, record.id),
                missing_is=f"{entry.name} {record.id}",
            )
            row.update(status=UPDATED, before=clean(before), after=clean(after))
            data = body.get("data")
            if isinstance(data, dict) and (lost := _not_kept(Record(entry, data, {}), after)):
                row["not_kept"] = lost
            return row

        rows = await _each(planned, one, lambda change, error: {"id": change["id"], "status": FAILED, **error})
        failed = [row for row in rows if row["status"] == FAILED]
        if failed and len(failed) == len(rows):  # nothing was written: the platform must not read a success
            _raise_all(entry, failed)
        counts = {status: sum(row["status"] == status for row in rows) for status in (UPDATED, UNCHANGED, FAILED)}
        return {"record_type": entry.name, **counts, "records": rows}

    def _plan(self, words: Dictionary, entry: RecordType, changes: Any) -> list[dict[str, Any]]:
        """Every change of the call, checked whole before the first call: one bad line refuses them all."""
        if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_CHANGES:
            raise Refused(f"`changes` is a list of 1 to {MAX_CHANGES} records")
        planned: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, change in enumerate(changes):
            try:
                if not isinstance(change, dict) or set(change) - {"id", "set", "was"}:
                    raise Refused('a change is {"id", "set", "was"}')
                record_id = _id(change.get("id"))
                if record_id in seen:
                    raise Refused(f"{entry.name} {record_id} is there twice")
                seen.add(record_id)
                values = self._checked(words, entry, change.get("set"), creating=False)
                was = change.get("was") or {}
                if not isinstance(was, dict) or set(was) - set(values):
                    raise Refused("`was` holds the current value of the fields of `set`, and no other")
            except Refused as error:
                raise Refused(f"changes[{index}]: {_bare(error)}") from error
            planned.append({"id": record_id, "set": values, "was": was})
        return planned

    @staticmethod
    def _difference(record: Record, change: dict[str, Any]) -> dict[str, Any]:
        """The current value of each field the change replaces; `Conflict` when the caller did not know it."""
        before: dict[str, Any] = {}
        for name, wanted in change["set"].items():
            current = record.value(name)
            if same(current, wanted):
                continue
            if name not in change["was"]:
                if not is_empty(current):
                    raise Conflict(f"`{name}` holds a value `was` does not state: read the record, then say what it is")
            elif not same(current, change["was"][name]):
                raise Conflict(f"`{name}` no longer holds the value `was` states: somebody changed it, read it again")
            before[name] = current
        return before

    async def _names(self, entry: RecordType, changes: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
        """The names of the records the new links name, so the card says who, not a number. One call per record;
        a link to a record that does not exist is refused here."""
        targets = {
            (target.name, record_id): target
            for values in changes
            for name, value in values.items()
            if name in entry.links and value
            for target, record_id in (_target(name, value, entry.links[name]),)
        }
        self._affordable(len(targets))
        gate = asyncio.Semaphore(PARALLEL)

        async def one(key: tuple[str, str]) -> tuple[tuple[str, str], str]:
            async with gate:
                return key, (await self._read(targets[key], key[1])).name

        return dict(await asyncio.gather(*(one(key) for key in targets)))

    def _affordable(self, calls: int) -> None:
        """Refuse a batch the day's budget cannot finish, rather than stop in its middle."""
        counter = getattr(self.client, "counter", None)
        if counter is not None and (left := counter.left(caller())) < calls:
            raise RateLimited(f"this needs {calls} BoondManager calls and {left} are left today; nothing was sent")

    # ─────────────────────────── delete ───────────────────────────

    def _deletable(self, record_type: str) -> RecordType:
        entry = self._opened(record_type)
        if not self.allow_delete:
            raise Refused("the administrator of this connector has not allowed deletions (`allow_delete`)")
        return entry

    async def _named(self, entry: RecordType, record_id: str, name: str) -> Record:
        record = await self._read(entry, _id(record_id))
        if record.name.casefold() != name.strip().casefold():
            raise Conflict(f"{entry.name} {record_id} is not named so: read it again before deleting it")
        return record

    async def preview_delete(self, record_type: str, record_id: str, name: str) -> dict[str, Any]:
        record = await self._named(self._deletable(record_type), record_id, name)
        shown = record.shown(await self.dictionary.get())
        links = {k: v.get("name") or v["id"] for k, v in shown.get("links", {}).items() if isinstance(v, dict)}
        return {"deletes": record.title, **shown["fields"], **links}

    async def delete(self, record_type: str, record_id: str, name: str) -> dict[str, Any]:
        entry = self._deletable(record_type)
        record = await self._named(entry, record_id, name)
        await self.client.request("DELETE", f"/{entry.path}/{record.id}", missing_is=f"{entry.name} {record.id}")
        return {"status": "deleted", "record_type": entry.name, "id": record.id, "name": record.name}


# ─────────────────────────── helpers ───────────────────────────


def _bare(error: BoondError) -> str:
    """The message without its code: it goes into another error, which has its own."""
    return str(error).removeprefix(f"{error.code}: ")


async def _each(
    changes: list[dict[str, Any]],
    one: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    failed: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
) -> list[dict[str, Any]]:
    """`one` for every change, a few at a time, in order; a failure is that record's row and stops no other."""
    gate = asyncio.Semaphore(PARALLEL)

    async def run(change: dict[str, Any]) -> dict[str, Any]:
        async with gate:
            try:
                return await one(change)
            except Unanswered as error:
                return failed(change, {"problem": f"{error}; it may have been applied: read the record"})
            except BoondError as error:
                return failed(change, {"problem": str(error)})

    return list(await asyncio.gather(*(run(change) for change in changes)))


def _raise_all(entry: RecordType, failed: list[dict[str, Any]]) -> None:
    told = "; ".join(f"{entry.name} {row['id']}: {row['problem']}" for row in failed[:5])
    more = f"; and {len(failed) - 5} more" if len(failed) > 5 else ""
    unsure = any("may have been applied" in row["problem"] for row in failed)
    head = "no change is confirmed" if unsure else "nothing was changed"
    raise (BackendError if unsure else Conflict)(f"{head}. {told}{more}")


def _not_kept(record: Record, values: dict[str, Any]) -> list[str]:
    """What BoondManager answers otherwise than it was sent: it took the call and not the value."""
    return sorted(
        name
        for name, value in values.items()
        if (name in record.attributes or name in record.relationships) and not same(record.value(name), value)
    )


def _readable(
    words: Dictionary, entry: RecordType, name: str, value: Any, names: dict[tuple[str, str], str] | None = None
) -> str:
    """A value as a person reads it on the card: a code with its label, a link with its name, `(empty)`."""
    if is_empty(value):
        return "(empty)"
    if name in entry.links:
        kind, _, record_id = str(value).rpartition("/")
        kind = kind or entry.links[name][0]
        known = (names or {}).get((kind, record_id))
        return f"{known} ({kind} {record_id})" if known else f"{kind} {record_id}"
    if (label := words.label(entry.name, name, value)) is not None:
        return f"{label} ({value})"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):
        return ", ".join(f"{key} {item}" for key, item in value.items() if not is_empty(item))
    return str(value)


def _cleaned(out: dict[str, Any]) -> dict[str, Any]:
    cleaned = clean(out)
    assert isinstance(cleaned, dict)
    return cleaned


def _bounded(out: dict[str, Any]) -> dict[str, Any]:
    size = len(json.dumps(out, ensure_ascii=False).encode())
    if size > MAX_ANSWER_BYTES:
        raise Refused(
            f"the answer is too long ({size // 1000} kB): ask for fewer records (`page_size`) or name the `fields`"
        )
    return out
