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

from ..errors import BackendError, BoondError, Conflict, NotFound, RateLimited, Refused, Unanswered
from . import card, registry, wording
from .client import caller
from .dictionary import Dictionary, DictionaryCache
from .registry import TYPES, RecordType, Rows
from .values import (
    check,
    clean,
    expected,
    is_empty,
    mask,
    masked,
    rows_complete,
    rows_kept,
    rows_known,
    rows_named,
    rows_read,
    rows_sent,
    same,
)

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


def bare_id(value: Any, what: str = "id") -> str:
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


def entry_name(entry: RecordType, attributes: dict[str, Any]) -> str:
    return mask(" ".join(str(attributes[t]).strip() for t in entry.titles if attributes.get(t)))[:200]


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
        owner = self.link(entry.named_by) if entry.named_by else None
        of = names.get((owner[0].name, owner[1]), "") if owner else ""
        self.name = " ".join(part for part in (entry_name(entry, self.attributes), of) if part)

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
        kind = self.entry.fields.get(name)
        return rows_read(kind, self.attributes.get(name)) if isinstance(kind, Rows) else self.attributes.get(name)

    def shown(self, words: Dictionary, only: Iterable[str] | None = None) -> dict[str, Any]:
        """The record as a tool answers it: what the registry serves and is not empty, codes with their label."""
        keep = None if only is None else set(only)
        fields: dict[str, Any] = {}
        labels: dict[str, str] = {}
        for name in sorted(self.entry.readable):
            value = self.value(name)
            if (keep is not None and name not in keep) or is_empty(value):
                continue
            fields[name] = clean(value, self.entry.locked)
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

    def names_link(self, kind: str, record_id: str) -> bool:
        """Whether any of its links names that record."""
        return any(
            (found := self.link(name)) and (found[0].name, found[1]) == (kind, record_id) for name in self.relationships
        )

    def documents(self) -> list[dict[str, str]]:
        """The files its relationships name, with the names the answer included."""
        found: dict[str, dict[str, str]] = {}
        for relation in self.relationships.values():
            data = relation.get("data") if isinstance(relation, dict) else None
            for item in data if isinstance(data, list) else [data]:
                if isinstance(item, dict) and item.get("type") == "document" and item.get("id"):
                    name = self.names.get(("document", str(item["id"])), "")
                    found[str(item["id"])] = {"id": str(item["id"]), "name": name}
        return list(found.values())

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
            names[(found[0].name, found[1])] = entry_name(found[0], item["attributes"])
        elif isinstance(item, dict) and item.get("type") == "document" and isinstance(item.get("attributes"), dict):
            names[("document", str(item.get("id")))] = mask(str(item["attributes"].get("name") or ""))
    return names


class Records:
    def __init__(
        self,
        client: Any,
        *,
        writable: Iterable[str] = (),
        allow_delete: bool = False,
        families: Iterable[str] = (),
    ) -> None:
        self.client = client
        self.families = frozenset(families)
        self.types = registry.served(self.families)
        self.writable = frozenset(writable)
        self.allow_delete = allow_delete
        self.dictionary = DictionaryCache(client, locked=registry.NEVER if self.families else registry.FORBIDDEN)

    def type_of(self, name: str) -> RecordType:
        entry = self.types.get(name)
        if entry is not None:
            return entry
        closed = TYPES.get(name)
        if closed is not None and closed.family:
            raise self.closed(closed.family)
        raise Refused(f"`{name}` is not a record type; the types are {', '.join(self.types)}")

    def record(self, entry: RecordType, data: dict[str, Any], names: dict[tuple[str, str], str]) -> Record:
        """What BoondManager answered, without its links to records of a closed family."""
        relationships = data.get("relationships")
        kept: dict[str, Any] = {}
        for name, relation in (relationships if isinstance(relationships, dict) else {}).items():
            told = relation.get("data") if isinstance(relation, dict) else None
            if isinstance(told, list):
                kept[name] = {"data": [one for one in told if not self._closed_type(one)]}
            elif not self._closed_type(told):
                kept[name] = relation
        return Record(entry, {**data, "relationships": kept}, names)

    def _closed_type(self, reference: Any) -> bool:
        found = _reference(reference)
        return found is not None and found[0].name not in self.types

    def _hidden(self, entry: RecordType, data: dict[str, Any]) -> bool:
        """What is about a record this server does not serve is not served either: the action on a person, the
        validation of a leave request, the notification of one."""
        relation = (data.get("relationships") or {}).get("dependsOn")
        parent = relation.get("data") if isinstance(relation, dict) else None
        if entry.name == "action":
            found = _reference(parent)
            return found is None or found[0].name not in self.action_parents
        if entry.name in ("notification", "log") and self.families != frozenset(registry.FAMILIES):
            attributes = data.get("attributes") or {}
            told = attributes.get("parentType" if entry.name == "notification" else "typeOf")
            words = {str(word).lower() for word in (told if isinstance(told, list) else [told]) if word}
            if isinstance(parent, dict):
                words.add(str(parent.get("type", "")).lower())
            return not words or not all(self._open_subject(word) for word in words)
        return self._closed_type(parent)

    def _open_subject(self, wire: str) -> bool:
        """Whether what BoondManager writes about may be read here. An action does not say on whom it is."""
        found = registry.by_wire(wire)
        if found is None:
            return wire in registry.NOT_PERSONAL
        return found.name in self.types and (found.name != "action" or "personnel_actions" in self.families)

    def require(self, family: str) -> None:
        if family not in self.families:
            raise self.closed(family)

    @staticmethod
    def closed(family: str) -> Refused:
        return Refused(
            f"the administrator of this connector has not opened `{family}` (`sensitive_data`): "
            f"{registry.FAMILIES[family]}"
        )

    @property
    def action_parents(self) -> tuple[str, ...]:
        people = registry.PEOPLE if "personnel_actions" in self.families else ()
        return (*registry.ACTION_PARENTS, *people)

    # ─────────────────────────── what there is ───────────────────────────

    def describe(self, record_type: str | None = None) -> dict[str, Any]:
        """The types, or one type's fields. No call to BoondManager."""
        if record_type is None:
            out: dict[str, Any] = {"record_types": [self._summary(entry) for entry in self.types.values()]}
            if closed := {name: text for name, text in registry.FAMILIES.items() if name not in self.families}:
                out["closed_by_the_administrator"] = closed
            return out
        entry = self.type_of(record_type)
        return {
            **self._summary(entry),
            "fields": [
                {"name": name, "value": expected(kind), "required": name in entry.required, **_when(entry, name)}
                for name, kind in entry.fields.items()
            ],
            "links": [
                {
                    "name": name,
                    "value": _link_form(self._accepted(entry, name)),
                    "required": name in entry.required,
                    **_when(entry, name),
                }
                for name in entry.links
            ],
            "read_only": sorted((*entry.read_only, *entry.read_only_links)),
        }

    def _is_linkable(self, entry: RecordType, name: str) -> bool:
        return name in self.types and (entry.name != "action" or name in self.action_parents)

    def _accepted(self, entry: RecordType, name: str) -> tuple[str, ...]:
        """The record types a link may name: an action's never names a person while that family is closed."""
        if (entry.name, name) != ("action", "dependsOn"):
            return entry.links[name]
        return tuple(kind for kind in self.action_parents if kind in entry.links[name])

    def _summary(self, entry: RecordType) -> dict[str, Any]:
        opened = entry.name in self.writable
        out: dict[str, Any] = {"record_type": entry.name}
        if entry.of:
            out["is"] = f"a part of a {entry.of}, under the same id: read it with get_record"
        elif not entry.searchable:
            out["search"] = f"with `linked_to` only: a {', a '.join(entry.listed_under)}"
        else:
            out["search"] = True
        if entry.searchable and entry.monthly:
            out["search_needs"] = "`month_from` and `month_to`, or `linked_to` a resource"
        if entry.searchable and entry.periods:
            out["dated_by"] = list(entry.periods)
        if entry.searchable and entry.belongs_to:
            out["linked_to"] = [n for n in (*entry.belongs_to, *entry.listed_under) if self._is_linkable(entry, n)]
        if entry.words_in:
            opened_words = [n for n in entry.words_in if n != "files" or "documents" in self.families]
            out["keywords_in"] = opened_words
        out["create"] = opened and entry.creatable
        out["update"] = opened and entry.updatable
        out["delete"] = opened and entry.deletable and self.allow_delete
        return out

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
        states: list[int | str] | None = None,
        types: list[int] | None = None,
        manager_id: str | None = None,
        agency_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        dated_by: str | None = None,
        month_from: str | None = None,
        month_to: str | None = None,
        keywords_in: str | None = None,
        fields: list[str] | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        entry = self.type_of(record_type)
        if not 1 <= page_size <= MAX_PAGE_SIZE or page < 1:
            raise Refused(f"`page` starts at 1 and `page_size` is 1 to {MAX_PAGE_SIZE}")
        self._known_fields(entry, fields)
        parent, _, parent_id = (linked_to or "").partition("/")
        if entry.name == "action" and parent not in self.action_parents:
            raise Refused(
                'actions are listed for one record: give `linked_to`, such as "company/12" '
                f"({', '.join(self.action_parents)})"
                + ("" if "personnel_actions" in self.families else "; those of a person are not served")
            )
        words = await self.dictionary.get()
        filters = {
            "keywords": keywords and keywords.strip(), "states": states, "types": types, "manager_id": manager_id,
            "agency_id": agency_id, "date_from": date_from, "date_to": date_to, "dated_by": dated_by,
            "month_from": month_from, "month_to": month_to, "keywords_in": keywords_in,
        }  # fmt: skip
        params: dict[str, Any] = {"page": page, "maxResults": page_size}
        whole = mixed = False
        if parent in entry.listed_under:
            if given := [name for name, value in filters.items() if value]:
                raise Refused(f"the {entry.name} records of a {parent} are listed whole: leave out {', '.join(given)}")
            tab = entry.listed_under[parent]
            await self._served(parent, bare_id(parent_id, "linked_to"))
            path = f"/{self.type_of(parent).path}/{bare_id(parent_id, 'linked_to')}/{tab}"
            whole = tab in registry.UNPAGED
            mixed = tab in registry.MIXED
        elif not entry.searchable:
            raise Refused(
                f"the {entry.name} records are listed for one record only: give `linked_to`, such as "
                f'"{next(iter(entry.listed_under), entry.of)}/12"'
                if entry.listed_under
                else f"a {entry.name} is a part of a {entry.of}: read it with get_record, under the {entry.of}'s id"
            )
        else:
            path = f"/{entry.path}"
            whole = not entry.paged
            self._filtered(words, entry, params, filters, linked_to)
        if whole:
            if page > 1:
                raise Refused(f"the {entry.name} records are listed whole, on page 1")
            del params["page"], params["maxResults"]
        if mixed:  # read at once: a page with a record missing would tell that one of a closed family is there
            params.update(page=1, maxResults=registry.MIXED_PAGE)
        body = await self.client.get(path, params, missing_is=linked_to or None)
        records = self._records(entry, body)
        self._narrowed(entry, records, filters, "" if parent in entry.listed_under else linked_to or "")
        total = ((body.get("meta") or {}).get("totals") or {}).get("rows")
        if mixed:
            total, records = len(records), records[(page - 1) * page_size : page * page_size]
        partial = entry.name in registry.PARTIAL and self.families != frozenset(registry.FAMILIES)
        if entry.name == "action":
            partial = "personnel_actions" not in self.families
        if partial:
            total = None  # it counts what is left out
        out: dict[str, Any] = {
            "record_type": entry.name,
            "records": [r.shown(words, fields) for r in records],
            "total": len(records) if whole or not isinstance(total, int) else total,
            "page": page,
        }
        if whole:
            pass
        elif isinstance(total, int):
            if page * page_size < total:
                out["next_page"] = page + 1
        elif len(body.get("data") or []) >= page_size:  # no count, and a full page: there may be more
            del out["total"]
            out["next_page"] = page + 1
        if partial:
            out.pop("total", None)
            out["note"] = "those about a closed family are not served, whether there are any or not"
            if entry.name == "action":
                out["note"] = "actions on a person are not served, whether there are any or not"
        return bounded(out)

    def _filtered(
        self,
        words: Dictionary,
        entry: RecordType,
        params: dict[str, Any],
        given: dict[str, Any],
        linked_to: str | None,
    ) -> None:
        """The query of a search of all the records of a type."""
        params.update(entry.fixed)
        if entry.name == "validation":
            params["documentTypes[]"] = [n for n, family in registry.VALIDATED.items() if family in self.families]
        terms = [given["keywords"]] if given["keywords"] else []
        self._looked_in(entry, params, terms, given["keywords_in"], linked_to)
        if linked_to:
            terms.append(self._belongs_to(entry, linked_to))
        if terms:
            if not entry.worded:
                raise Refused(f"the {entry.name} records are not searched by words nor by link: list them")
            params["keywords"] = " ".join(terms)
        for name, listed, codes in (
            (entry.state_filter, "state", given["states"]),
            (entry.type_filter, entry.type_field, given["types"]),
        ):
            if not codes:
                continue
            if name is None:
                raise Refused(f"a {entry.name} is not searched by {'state' if listed == 'state' else 'type'}")
            for code in codes:
                if listed == "state" and entry.state_words:
                    if code not in entry.state_words:
                        raise Refused(f"the states of a {entry.name} are {', '.join(entry.state_words)}")
                else:
                    check(listed, registry.CODE, code)
                    self._known_code(words, entry, listed, code)
            params[f"{name}[]"] = codes
        if (given["manager_id"] or given["agency_id"]) and not entry.perimeter:
            raise Refused(f"the {entry.name} records are not searched by manager nor by agency")
        if given["manager_id"] and given["agency_id"]:
            params["narrowPerimeter"] = True  # both, where BoondManager's own default is either
        if given["manager_id"]:
            params["perimeterManagers[]"] = [bare_id(given["manager_id"], "manager_id")]
        if given["agency_id"]:
            params["perimeterAgencies[]"] = [bare_id(given["agency_id"], "agency_id")]
        first, last = given["month_from"], given["month_to"]
        if entry.monthly:
            for name in ("month_from", "month_to"):
                if not given[name]:
                    raise Refused(f"the {entry.name} records are searched by month: give `month_from` and `month_to`")
                check(name, registry.MONTH, given[name])
            params.update(startMonth=first, endMonth=last)
        elif first or last:
            raise Refused(f"a {entry.name} is not searched by month: use `date_from` and `date_to`")
        if given["date_from"] or given["date_to"]:
            by = given["dated_by"] or next(iter(entry.periods), None)
            if by not in entry.periods:
                known = ", ".join(entry.periods)
                raise Refused(
                    f"a {entry.name} is searched by these dates: {known}" if known else f"a {entry.name} has no date"
                )
            for name in ("date_from", "date_to"):
                check(name, registry.DAY, given[name] or "")
            params.update(
                period=by, startDate=given["date_from"] or "2000-01-01", endDate=given["date_to"] or "2100-12-31"
            )
        elif given["dated_by"]:
            raise Refused("`dated_by` goes with `date_from` or `date_to`")

    def _looked_in(
        self, entry: RecordType, params: dict[str, Any], terms: list[str], where: str | None, linked_to: str | None
    ) -> None:
        """Where BoondManager looks for the words. In people it looks into their files unless it is told otherwise,
        and never into an id then."""
        if where is not None and where not in entry.words_in:
            raise Refused(f"`keywords_in` of a {entry.name} is one of: {', '.join(entry.words_in) or 'none'}")
        if where is not None and not terms:
            raise Refused("`keywords_in` goes with `keywords`")
        if where is not None and linked_to:
            raise Refused("`keywords_in` does not go with `linked_to`: BoondManager would look for the link there too")
        if where == "files":
            self.require("documents")
        if "files" in entry.words_in and terms:
            if linked_to:
                raise Refused(f"a {entry.name} is searched by words or by `linked_to`, not both")
            where = where or ("full_name" if len(terms[0].split()) > 1 else "last_name")
        if where is not None:
            params["keywordsType"] = entry.words_in[where]

    def _belongs_to(self, entry: RecordType, linked_to: str) -> str:
        kind, _, record_id = linked_to.partition("/")
        if kind not in entry.belongs_to or not _ID.fullmatch(record_id):
            kinds = ", ".join((*entry.belongs_to, *entry.listed_under)) or "nothing"
            raise Refused(
                f'`linked_to` must be a record type and an id, such as "company/12"; a {entry.name} is searched by: '
                f"{kinds}"
            )
        self.type_of(kind)
        return f"{TYPES[kind].reference}{record_id}"

    async def _served(self, kind: str, record_id: str) -> None:
        """Refuse what is asked about an action on a person while those are closed: only reading it tells."""
        if kind == "action" and "personnel_actions" not in self.families:
            await self.read(self.type_of(kind), record_id)

    @staticmethod
    def _known_fields(entry: RecordType, fields: list[str] | None) -> None:
        unknown = sorted(set(fields or ()) - entry.readable - entry.readable_links)
        if unknown:
            raise Refused(f"a {entry.name} has no field {', '.join(unknown)} here; see describe_record_types")

    def _records(self, entry: RecordType, body: dict[str, Any]) -> list[Record]:
        names = _included(body)
        listed = body.get("included") if entry.in_included else body.get("data")
        rows = [row for row in (listed if isinstance(listed, list) else []) if isinstance(row, dict)]
        if entry.listed_under:  # a tab lists groupments among deliveries, inactivities too
            rows = [row for row in rows if str(row.get("type", entry.wire)).lower() == entry.wire]
        return [self.record(entry, row, names) for row in rows if not self._hidden(entry, row)]

    @staticmethod
    def _narrowed(entry: RecordType, records: list[Record], given: dict[str, Any], linked_to: str) -> None:
        """BoondManager ignores a filter it does not take and answers the whole table: never pass that off."""

        def told(record: Record) -> BackendError:
            return BackendError(
                f"BoondManager answered {record.title}, which the filter excludes: it ignored the filter, so this "
                "list would be wrong. Search without it"
            )

        for record in records:
            for name, codes in (("state", given["states"]), (entry.type_field, given["types"])):
                if codes and name in record.attributes and record.attributes[name] not in codes:
                    raise told(record)
            for name, wanted in (("mainManager", given["manager_id"]), ("agency", given["agency_id"])):
                if wanted and (found := record.link(name)) and found[1] != wanted:
                    raise told(record)
        kind, _, record_id = linked_to.partition("/")
        direct = [found[1] for record in records if (found := record.link(kind))]
        if direct and record_id not in direct and not any(record.names_link(kind, record_id) for record in records):
            raise told(records[0])

    async def get(self, record_type: str, record_id: str) -> dict[str, Any]:
        entry = self.type_of(record_type)
        if not entry.gettable:
            raise Refused(f"a {entry.name} is only listed: use search_records")
        record = await self.read(entry, bare_id(record_id))
        out = {"record_type": record.entry.name, **record.shown(await self.dictionary.get())}
        if "documents" in self.families and (documents := record.documents()):
            out["documents"] = documents
        if withheld := record.withheld():
            out["withheld"] = withheld
        return bounded(out)

    async def read(self, entry: RecordType, record_id: str) -> Record:
        body = await self.client.get(entry.where(record_id), missing_is=f"{entry.name} {record_id}")
        data = body.get("data")
        if not isinstance(data, dict) or str(data.get("id")) != record_id:
            raise BackendError(f"BoondManager did not answer the {entry.name} {record_id} it was asked for")
        if self._hidden(entry, data):
            told = "a person: personnel notes are" if entry.name == "action" else "a record of a closed family: it is"
            raise Refused(f"{entry.name} {record_id} is on {told} not served")
        return self.record(entry, data, _included(body))

    async def whose(self, entry: RecordType, record: Record) -> Record:
        """The record, a part of one under the name of whose it is: a tab does not say it, and a card must."""
        if entry.of:
            record.name = (await self.read(self.type_of(entry.of), record.id)).name
        return record

    async def rights(self, record_type: str, record_id: str) -> dict[str, Any]:
        """What the person may do with a record, as BoondManager says it: the gestures and the tabs, by name."""
        entry = self.type_of(record_type)
        if entry.listed_under and not entry.gettable:
            raise Refused(f"a {entry.name} has no rights of its own")
        if not entry.has_rights:
            raise Refused(f"BoondManager does not say the rights on a {entry.name}")
        found, named = bare_id(record_id), f"the rights of {entry.name} {record_id}"
        await self._served(entry.name, found)
        body = await self.client.get(f"/{entry.path}/{found}/rights", missing_is=named)
        attributes = (body.get("data") or {}).get("attributes") or {}
        tabs = {name: held for name, held in (attributes.get("apis") or {}).items() if isinstance(held, dict)}
        return {
            "record_type": entry.name,
            "id": found,
            "may": sorted(name for name, allowed in (attributes.get("actions") or {}).items() if allowed is True),
            "reads": sorted(name for name, held in tabs.items() if held.get("read") is True),
            "writes": sorted(name for name, held in tabs.items() if held.get("write") is True),
        }

    async def me(self) -> dict[str, Any]:
        """The BoondManager account the call is made with. Named fields only: the answer carries the person's token."""
        data = (await self.client.get("/application/current-user")).get("data")
        if not isinstance(data, dict):
            raise BackendError("BoondManager did not say whose account this is")
        attributes = data.get("attributes") or {}
        kept = ("firstName", "lastName", "login", "level", "isOwner", "language", "timezone", "narrowPerimeter")
        return {
            "resource_id": str(data.get("id", "")),
            **{name: attributes[name] for name in kept if not is_empty(attributes.get(name))},
        }

    # ─────────────────────────── writes: what is checked before any call ───────────────────────────

    def opened(self, record_type: str, write: str = "") -> RecordType:
        """The type, open to writing; `write` is the kind of write it must take."""
        entry = self.type_of(record_type)
        if not entry.writable:
            raise Refused(f"a {entry.name} is read only here")
        takes = {"created": entry.creatable, "updated": entry.updatable, "deleted": entry.deletable}
        if not takes.get(write, True):
            raise Refused(f"a {entry.name} is a part of a {entry.of}: it is never {write}, only changed")
        if entry.name not in self.writable:
            raise Refused(
                f"the administrator of this connector has not opened the {entry.name} records to writing "
                "(`writable_record_types`)"
            )
        return entry

    def _known_code(self, words: Dictionary, entry: RecordType, name: str, value: Any) -> None:
        actions = (entry.name, name) == ("action", "typeOf")
        codes = words.action_codes(self.action_parents) if actions else words.codes(entry.name, name)
        if codes is not None and value not in codes:
            listed = ", ".join(f"{code} {mask(text)}" for code, text in list(codes.items())[:40])
            raise Refused(f"{value!r} is not a `{name}` of a {entry.name}; the codes are {listed}")

    def checked(self, words: Dictionary, entry: RecordType, given: Any, *, creating: bool) -> dict[str, Any]:
        """The fields and links of a write, each known, writable and of its kind."""
        if not isinstance(given, dict) or not given:
            raise Refused("give at least one field, as an object of field name to value")
        for name, value in given.items():
            if not creating and name in entry.creation_only:
                raise Refused(f"`{name}` of a {entry.name} is set when it is created and does not change after")
            if creating and name in entry.update_only:
                raise Refused(f"BoondManager takes no `{name}` when a {entry.name} is created: set it after")
            if masked(value):
                raise Refused(
                    f"`{name}` quotes what this server hid (`[redacted]`): written, it would replace the original. "
                    "Change this field in BoondManager"
                )
            if name in entry.links:
                if value == "" and name not in entry.required:
                    continue
                self.type_of(_target(name, value, self._accepted(entry, name))[0].name)
            elif name in entry.fields:
                check(name, entry.fields[name], value)
                if creating and isinstance(entry.fields[name], Rows):
                    rows_known(name, value, None)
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
    def _body(
        entry: RecordType, values: dict[str, Any], record_id: str | None = None, held: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """The JSON:API body: attributes and relationships, nothing the caller did not ask for. `held` is what the
        record holds, from which a line sent back takes what this server does not show."""
        data: dict[str, Any] = {"type": entry.wire if record_id is not None else entry.created_as or entry.wire}
        if record_id is not None:
            data["id"] = record_id
        data["attributes"] = {
            name: rows_sent(kind, value, (held or {}).get(name)) if isinstance(kind, Rows) else value
            for name, value in values.items()
            if (kind := entry.fields.get(name)) is not None
        }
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
        entry = self.opened(record_type, "created")
        words = await self.dictionary.get()
        values = self.checked(words, entry, fields, creating=True)
        names = await self.names_of(entry, [values])
        self._shown_whole(entry, values)
        entries = [(name, _readable(words, entry, name, value, names)) for name, value in values.items()]
        lines = card.laid(entries, card.ROOM)
        if len(lines) > card.ROOM:
            lines = card.laid(self._bare(entry, values), card.ROOM)
        out: dict[str, Any] = {"creates": entry.name, **card.fits(lines, card.ROOM, _LESS)}
        alike = await self.alike(entry, values)
        if alike is not None:
            out["already_there_under_this_name"] = alike or "none found"
        said = self.said(words, entry, values, names)
        return cleaned({**out, "card": wording.created(entry, entry_name(entry, values), said, alike)}, entry)

    async def alike(self, entry: RecordType, values: dict[str, Any]) -> list[str] | None:
        """The records already there under the name of a new one, five of them; `None` when a type has no name to look
        for."""
        title = entry_name(entry, values)
        if not (title and entry.searchable and entry.worded) or entry.monthly or entry.name == "action":
            return None
        asked: dict[str, Any] = {"keywords": title, "page": 1, "maxResults": MAX_PAGE_SIZE}
        if entry.alike:
            where, name = entry.alike
            asked.update(keywords=str(values[name]), keywordsType=entry.words_in[where])
        body = await self.client.get(f"/{entry.path}", asked)
        found = [r.title for r in self._records(entry, body) if r.name.casefold() == title.casefold()]
        return [name[:80] for name in found[:5]] + ([f"and {len(found) - 5} more"] if len(found) > 5 else [])

    @staticmethod
    def said(
        words: Dictionary, entry: RecordType, values: dict[str, Any], names: dict[tuple[str, str], str]
    ) -> list[tuple[str, Any]]:
        """The fields of a new record as they are said to a person."""
        return [
            (name, value if isinstance(value, bool) else _spoken(words, entry, name, value, names))
            for name, value in values.items()
        ]

    @staticmethod
    def _bare(entry: RecordType, values: dict[str, Any]) -> list[card.Entry]:
        """The fields of a new record with their codes and ids, and no name read elsewhere."""
        return [(name, written(entry, name, value)) for name, value in values.items()]

    def _shown_whole(self, entry: RecordType, values: dict[str, Any]) -> None:
        """Refuse a creation its card could not show, before the card and before the write."""
        card.fits(card.laid(self._bare(entry, values), card.ROOM), card.ROOM, _LESS)

    async def create(self, record_type: str, fields: dict[str, Any]) -> dict[str, Any]:
        entry = self.opened(record_type, "created")
        values = self.checked(await self.dictionary.get(), entry, fields, creating=True)
        self._shown_whole(entry, values)
        return await self.post(entry, values)

    async def post(self, entry: RecordType, values: dict[str, Any]) -> dict[str, Any]:
        """One checked record, created; its row of the answer."""
        try:
            body = await self.client.request("POST", f"/{entry.path}", json_body=self._body(entry, values))
        except Unanswered as error:
            raise Unanswered(
                f"{bare(error)}; the {entry.name} may have been created: search for it before proposing it again"
            ) from error
        data = body.get("data")
        if not isinstance(data, dict) or not data.get("id"):
            raise BackendError(f"BoondManager answered no id for the {entry.name}: search for it before trying again")
        record = Record(entry, data, _included(body))
        out: dict[str, Any] = {"status": "created", "record_type": entry.name, "id": record.id, "name": record.name}
        if lost := _not_kept(record, values):
            out["not_kept"] = lost
        if unsure := _not_confirmed(record, values):
            out["not_confirmed"] = unsure
        return out

    # ─────────────────────────── update ───────────────────────────

    async def preview_update(self, record_type: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        entry = self.opened(record_type, "updated")
        words = await self.dictionary.get()
        planned = self._plan(words, entry, changes)
        self.affordable(len(planned) * (2 if entry.of else 1))
        targets = await self.names_of(entry, [change["set"] for change in planned])

        async def one(change: dict[str, Any]) -> dict[str, Any]:
            record = await self.whose(entry, await self.read(entry, change["id"]))
            return self.told(words, record, change, targets)

        rows = await each(planned, one, lambda change, error: {"id": change["id"], **error})
        out = self.lines_of(entry, rows, card.ROOM)
        return cleaned({**out, "card": wording.changed(entry, rows)}, entry)

    def told(
        self, words: Dictionary, record: Record, change: dict[str, Any], targets: dict[tuple[str, str], str]
    ) -> dict[str, Any]:
        """What a change does to one record, for the card: in words, and with bare codes and ids."""
        entry = record.entry
        before = self._difference(record, change)
        row: dict[str, Any] = {"record": record.title, "id": record.id, "name": record.name}
        full, bare_ones, said = [], [], []
        pairs: dict[str, tuple[str, str]] = {}  # the two values of a change, when a person can read both whole
        for name, wanted in change["set"].items():
            kind = entry.fields.get(name)
            if name not in before:  # it is written if somebody changes it back before the approval
                known = change["was"].get(name)
                kept = name in change["was"] and same(known, wanted)  # and then a new value is a conflict
                if kept:
                    told = "stays as it is"
                elif name in change["was"] or isinstance(kind, Rows):
                    told = _bare_change(entry, name, known, wanted)
                else:
                    told = written(entry, name, wanted)
                    long = _readable(words, entry, name, wanted, targets)
                    full.append((name, f"{long} {ALREADY}"))
                    said.append((name, f"{_spoken(words, entry, name, wanted, targets)} {ALREADY}"))
                    bare_ones.append((name, told))
                    continue
                full.append((name, f"{told} {ALREADY}"))
                said.append(
                    (name, f"{_spoken(words, entry, name, wanted, targets)} {ALREADY}" if kept else full[-1][1])
                )
                bare_ones.append((name, told))
                continue
            was = before[name]
            short = long = _bare_change(entry, name, was, wanted)
            spoken = None
            if isinstance(kind, Rows) and (unserved := _unserved(record, name)):  # the documented body has no place
                short = long = f"{short}; held and not sent: " + ", ".join(
                    f"{key} of {count} line(s)" for key, count in sorted(unserved.items())
                )
            elif not isinstance(kind, Rows):
                old = _readable(words, entry, name, was, record.names)
                long = card.arrow(old, _readable(words, entry, name, wanted, targets))
                pair = [_spoken(words, entry, name, *one) for one in ((was, record.names), (wanted, targets))]
                spoken = card.arrow(*pair) if pair[0] != pair[1] else None  # two codes under one label
                if spoken == " → ".join(pair):
                    pairs[name] = (pair[0], pair[1])
            full.append((name, long))
            said.append((name, spoken or long))
            bare_ones.append((name, short))
        return {**row, "full": full, "bare": bare_ones, "said": said, "pairs": pairs}

    @staticmethod
    def lines_of(entry: RecordType, rows: list[dict[str, Any]], room: int) -> dict[str, Any]:
        """The rows of a batch as the card's lines. When the names are too long for it, ids and codes stay: that is
        what was checked to fit. One record that cannot be changed refuses the card: what stops it now may be over when
        the person approves, and it would then be changed under a card that said it would not."""
        stop_on_problems(entry, rows)

        def named(row: dict[str, Any], short: bool) -> str:
            return f"{entry.name} {row['id']}" if short or "record" not in row else str(row["record"])

        def told(row: dict[str, Any], short: bool) -> str:
            return "; ".join(f"{name}: {text}" for name, text in row["bare" if short else "full"])

        if len(rows) == 1:
            lines = card.laid([("record", named(rows[0], False)), *rows[0]["full"]], room)
            if len(lines) <= room:
                return dict(lines)
        for short in (False, True):
            lines = card.packed(
                "changes", (": ".join(t for t in (named(row, short), told(row, short)) if t) for row in rows)
            )
            if len(lines) <= room:
                break
        return dict(card.fits(lines, room, _FEWER))

    async def update(self, record_type: str, changes: list[dict[str, Any]]) -> dict[str, Any]:
        entry = self.opened(record_type, "updated")
        planned = self._plan(await self.dictionary.get(), entry, changes)
        self.affordable(2 * len(planned))

        async def one(change: dict[str, Any]) -> dict[str, Any]:
            return await self.write(await self.read(entry, change["id"]), change)

        rows = await each(planned, one, lambda change, error: {"id": change["id"], "status": FAILED, **error})
        failed = [row for row in rows if row["status"] == FAILED]
        if failed and len(failed) == len(rows):  # nothing was written: the platform must not read a success
            raise_all(entry, failed)
        counts = {status: sum(row["status"] == status for row in rows) for status in (UPDATED, UNCHANGED, FAILED)}
        return {"record_type": entry.name, **counts, "records": rows}

    async def write(self, record: Record, change: dict[str, Any]) -> dict[str, Any]:
        """One record just read, changed when it still holds what the change states; its row of the answer."""
        entry = record.entry
        before = self._difference(record, change)
        row: dict[str, Any] = {"id": record.id, "name": record.name}
        if not before:
            return {**row, "status": UNCHANGED}
        after = {name: change["set"][name] for name in before}
        body = await self.client.request(
            "PUT",
            entry.where(record.id),
            json_body=self._body(entry, after, record.id, record.attributes),
            missing_is=f"{entry.name} {record.id}",
        )
        data = body.get("data")
        answered = Record(entry, data, {}) if isinstance(data, dict) else None
        undo = {name: _undone(entry, name, was, after[name], answered) for name, was in before.items()}
        row.update(
            status=UPDATED,
            before=clean({name: one for name, (one, _) in undo.items()}, entry.locked),
            after=clean({name: other for name, (_, other) in undo.items()}, entry.locked),
        )
        unserved = [_unserved(record, name) for name in after if isinstance(entry.fields.get(name), Rows)]
        if held := {key: count for one in unserved for key, count in one.items()}:
            row["held_and_not_sent"] = held  # perhaps put there since the card was made
        if answered is not None:
            if lost := _not_kept(answered, after, record):
                row["not_kept"] = lost
            if unsure := _not_confirmed(answered, after):
                row["not_confirmed"] = unsure
        return row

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
                record_id = bare_id(change.get("id"))
                if record_id in seen:
                    raise Refused(f"{entry.name} {record_id} is there twice")
                seen.add(record_id)
                values = self.checked(words, entry, change.get("set"), creating=False)
                was = change.get("was") or {}
                if not isinstance(was, dict) or set(was) - set(values):
                    raise Refused("`was` holds the current value of the fields of `set`, and no other")
            except Refused as error:
                raise Refused(f"changes[{index}]: {bare(error)}") from error
            planned.append({"id": record_id, "set": values, "was": was})
        texts = (
            f"{entry.name} {change['id']}: "
            + "; ".join(
                f"{name}: {_bare_change(entry, name, change['was'].get(name), value)}"
                for name, value in change["set"].items()
            )
            for change in planned
        )
        # a line is kept for what only the record tells: what its lines hold that is not sent
        card.fits(card.packed("changes", texts), card.ROOM - 1, _FEWER)
        return planned

    @staticmethod
    def _difference(record: Record, change: dict[str, Any]) -> dict[str, Any]:
        """The current value of each field the change replaces; `Conflict` when the caller did not know it."""
        before: dict[str, Any] = {}
        for name, wanted in list(change["set"].items()):
            current = record.value(name)
            kind = record.entry.fields.get(name)
            if isinstance(kind, Rows):
                rows_known(name, wanted, current)
                wanted = change["set"][name] = rows_named(wanted, current)
                rows_complete(name, kind, wanted, current)
            if same(current, wanted):
                continue
            current = clean(current, record.entry.locked)  # as the caller read it
            if name not in change["was"]:
                if not is_empty(current):
                    raise Conflict(f"`{name}` holds a value `was` does not state: read the record, then say what it is")
            elif not same(current, change["was"][name]):
                raise Conflict(f"`{name}` no longer holds the value `was` states: somebody changed it, read it again")
            before[name] = current
        return before

    async def names_of(self, entry: RecordType, changes: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
        """The names of the records the new links name, so the card says who, not a number. One call per record;
        a link to a record that does not exist is refused here."""
        targets = {
            (target.name, record_id): target
            for values in changes
            for name, value in values.items()
            if name in entry.links and value
            for target, record_id in (_target(name, value, entry.links[name]),)
        }
        self.affordable(len(targets))
        gate = asyncio.Semaphore(PARALLEL)

        async def one(key: tuple[str, str]) -> tuple[tuple[str, str], str]:
            async with gate:
                return key, (await self.read(targets[key], key[1])).name

        return dict(await asyncio.gather(*(one(key) for key in targets)))

    def affordable(self, calls: int) -> None:
        """Refuse a batch the day's budget cannot finish, rather than stop in its middle."""
        counter = getattr(self.client, "counter", None)
        if counter is not None and (left := counter.left(caller())) < calls:
            raise RateLimited(f"this needs {calls} BoondManager calls and {left} are left today; nothing was sent")

    # ─────────────────────────── delete ───────────────────────────

    def deletable(self, record_type: str) -> RecordType:
        entry = self.opened(record_type, "deleted")
        if not self.allow_delete:
            raise Refused("the administrator of this connector has not allowed deletions (`allow_delete`)")
        return entry

    async def named(self, entry: RecordType, record_id: str, name: str) -> Record:
        record = await self.read(entry, bare_id(record_id))
        if record.name.casefold() != name.strip().casefold():
            raise Conflict(f"{entry.name} {record_id} is not named so: read it again before deleting it")
        return record

    async def preview_delete(self, record_type: str, record_id: str, name: str) -> dict[str, Any]:
        record = await self.named(self.deletable(record_type), record_id, name)
        shown = record.shown(await self.dictionary.get())
        links = {k: v.get("name") or v["id"] for k, v in shown.get("links", {}).items() if isinstance(v, dict)}
        held = [(name, card.in_words(value)) for name, value in {**shown["fields"], **links}.items()]
        lines = card.laid(held, card.ROOM)
        kept = dict(list(lines.items())[: card.ROOM])
        out: dict[str, Any] = {
            "deletes": record.title,
            **kept,
            **({"and": "more it holds"} if len(kept) < len(lines) else {}),
        }
        labels = shown.get("labels", {})
        told = [(name, labels.get(name, held_as)) for name, held_as in held if name not in record.entry.titles]
        most = wording.LINES - 1
        out["card"] = wording.deleted(record.entry, record.name, told[:most], len(told) > most)
        return cleaned(out, record.entry)

    async def delete(self, record_type: str, record_id: str, name: str) -> dict[str, Any]:
        entry = self.deletable(record_type)
        record = await self.named(entry, record_id, name)
        await self.client.request("DELETE", f"/{entry.path}/{record.id}", missing_is=f"{entry.name} {record.id}")
        return {"status": "deleted", "record_type": entry.name, "id": record.id, "name": record.name}


# ─────────────────────────── helpers ───────────────────────────


def _when(entry: RecordType, name: str) -> dict[str, bool]:
    if name in entry.creation_only:
        return {"set_at_creation_only": True}
    return {"set_after_creation_only": True} if name in entry.update_only else {}


def bare(error: BoondError) -> str:
    """The message without its code: it goes into another error, which has its own."""
    return str(error).removeprefix(f"{error.code}: ")


async def each(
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


_FEWER: Final = "fewer records or fewer fields in one call; one long text is changed in several calls, a part at a time"
#: Beside what a write asks for and the record holds already.
ALREADY: Final = "(already so)"
_LESS: Final = "shorter texts, or create the record first and complete it with update_records"


def _problems(entry: RecordType, failed: list[dict[str, Any]]) -> str:
    told = "; ".join(f"{entry.name} {row['id']}: {row['problem']}" for row in failed[:5])
    return told + (f"; and also {', '.join(row['id'] for row in failed[5:])}" if len(failed) > 5 else "")


def stop_on_problems(entry: RecordType, rows: list[dict[str, Any]]) -> None:
    """Refuse the card of a batch when a record of it cannot be written."""
    if stopped := [row for row in rows if "problem" in row]:
        # the platform keeps five hundred characters of a refusal: what to leave out comes first, whole
        left = len(rows) - len(stopped)
        ids = ", ".join(row["id"] for row in stopped)
        head = f"no card is made: propose the {left} other(s) without {ids}" if left else "no card is made"
        raise Conflict(f"{head}. {_problems(entry, stopped)}")


def raise_all(entry: RecordType, failed: list[dict[str, Any]]) -> None:
    unsure = any("may have been applied" in row["problem"] for row in failed)
    head = "no change is confirmed" if unsure else "nothing was changed"
    raise (BackendError if unsure else Conflict)(f"{head}. {_problems(entry, failed)}")


def _unserved(record: Record, name: str, ids: set[str] | None = None) -> dict[str, int]:
    """How many lines of a list hold each thing this server does not serve, such as a receipt."""
    kind, value = record.entry.fields[name], record.attributes.get(name)
    assert isinstance(kind, Rows)
    out: dict[str, int] = {}
    for row in value if isinstance(value, list) else []:
        if isinstance(row, dict) and (ids is None or str(row.get("id")) in ids):
            for key, item in row.items():
                if key not in kind.keys and key not in kind.echo and not is_empty(item):
                    out[key] = out.get(key, 0) + 1
    return out


def written(entry: RecordType, name: str, value: Any) -> str:
    """A value as the call holds it, with nothing read elsewhere."""
    kind = entry.fields.get(name)
    if is_empty(value):
        return "(empty)"
    return card.all_lines(kind, value) if isinstance(kind, Rows) and isinstance(value, list) else card.in_words(value)


def _bare_change(entry: RecordType, name: str, was: Any, wanted: Any) -> str:
    kind = entry.fields.get(name)
    if isinstance(kind, Rows) and isinstance(wanted, list):
        return card.lines_of(kind, was if isinstance(was, list) else [], wanted)
    return card.arrow(written(entry, name, was), written(entry, name, wanted))


def _undone(entry: RecordType, name: str, was: Any, sent: Any, answered: Record | None) -> tuple[Any, Any]:
    """The value before and the value after, such that sending them back swapped undoes the change: a line that was
    added is known by the id BoondManager gave it, a line that was removed comes back as a new one."""
    if not isinstance(entry.fields.get(name), Rows) or not isinstance(sent, list):
        return was, sent
    now = answered.value(name) if answered is not None and name in answered.attributes else sent
    ids = {row.get("id") for row in now or []}
    held = [row if row.get("id") in ids else {k: v for k, v in row.items() if k != "id"} for row in was or []]
    return held, now or []


def _not_kept(record: Record, values: dict[str, Any], before: Record | None = None) -> list[str]:
    """What BoondManager answers otherwise than it was sent: it took the call and not the value. A list whose lines
    come back without something they held and nobody asked to remove is one too."""
    lost: list[str] = []
    for name, value in values.items():
        if name not in record.attributes and name not in record.relationships:
            continue
        if isinstance(record.entry.fields.get(name), Rows):
            if not rows_kept(value, record.value(name)):
                lost.append(name)
            elif before is not None and isinstance(value, list):
                held = _unserved(before, name, {str(row["id"]) for row in value if row.get("id")})
                now = _unserved(record, name)
                lost.extend(f"{name} ({key} of a line)" for key, count in held.items() if now.get(key, 0) < count)
        elif not same(record.value(name), value):
            lost.append(name)
    return sorted(lost)


def _not_confirmed(record: Record, values: dict[str, Any]) -> list[str]:
    """What BoondManager's answer to a write does not mention: it may not have been kept."""
    return sorted(
        name
        for name, value in values.items()
        if not is_empty(value) and name not in record.attributes and name not in record.relationships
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
    return written(entry, name, value)


def _spoken(words: Dictionary, entry: RecordType, name: str, value: Any, names: dict[tuple[str, str], str]) -> str:
    """A value as it is said: a code by its label alone, a link by its name and number. The call holds the code."""
    if not is_empty(value) and name in entry.links:
        kind, _, record_id = str(value).rpartition("/")
        known = names.get((kind or entry.links[name][0], record_id))
        return f"{known} ({record_id})" if known else _readable(words, entry, name, value, names)
    if not is_empty(value) and (label := words.label(entry.name, name, value)) is not None:
        return label
    return _readable(words, entry, name, value, names)


def cleaned(out: dict[str, Any], entry: RecordType) -> dict[str, Any]:
    kept = clean(out, entry.locked)
    assert isinstance(kept, dict)
    return kept


def bounded(out: dict[str, Any]) -> dict[str, Any]:
    size = len(json.dumps(out, ensure_ascii=False).encode())
    if size > MAX_ANSWER_BYTES:
        raise Refused(
            f"the answer is too long ({size // 1000} kB): ask for fewer records (`page_size`) or name the `fields`"
        )
    return out
