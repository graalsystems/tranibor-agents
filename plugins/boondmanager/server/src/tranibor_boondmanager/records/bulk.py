# SPDX-License-Identifier: Apache-2.0
"""One decision on a long list: many records created, the same new values on many, or many deleted.

Up to a hundred records under one approval. The card names every one of them and counts them; the records in the same
case are told together. Each record is read again just before it is written, the one that no longer is what the call
says is left alone and reported, and one that fails stops no other. The same call sent again changes nothing, but for a
creation: BoondManager takes a record twice.
"""

from __future__ import annotations

from typing import Any, Final

from ..errors import BackendError, Conflict, NotFound, Refused
from . import card, wording
from .records import (
    FAILED,
    UNCHANGED,
    UPDATED,
    Record,
    Records,
    bare,
    bare_id,
    cleaned,
    each,
    entry_name,
    raise_all,
    stop_on_problems,
    written,
)
from .registry import RecordType, Rows
from .values import clean, is_empty, same

#: The most records of one bulk call: a card that names them all, and about three hundred BoondManager calls.
MAX_BULK: Final = 100
#: The characters the shared values may take, old and new together: each record's outcome repeats some of them.
MAX_SHARED: Final = 240
#: The characters of one value of a new record in a list; the card says it in words, a little longer.
MAX_CELL: Final = 400
CREATED: Final = "created"
DELETED: Final = "deleted"
GONE: Final = "already_gone"
_FEWER: Final = "fewer records in one call"
#: What helps to recognise a record before it is deleted, where its type has it.
_TELLING: Final = ("state", "typeOf", "company", "project", "dependsOn", "resource")

Row = dict[str, Any]


def _failed(change: Row, problem: Row) -> Row:
    return {"id": change["id"], **problem}


def _outcome(change: Row, problem: Row) -> Row:
    return {"id": change["id"], "status": FAILED, **problem}


def _answer(entry: RecordType, rows: list[Row], statuses: tuple[str, ...]) -> Row:
    failed = [row for row in rows if row["status"] == FAILED]
    if failed and len(failed) == len(rows):  # nothing was written: the platform must not read a success
        raise_all(entry, failed)
    return {
        "record_type": entry.name,
        **{status: sum(row["status"] == status for row in rows) for status in statuses},
        "records": rows,
    }


class Bulk:
    def __init__(self, records: Records) -> None:
        self.records = records
        self.client = records.client

    @staticmethod
    def _ids(ids: list[str], what: str) -> list[str]:
        if not 1 <= len(ids) <= MAX_BULK:
            raise Refused(f"`{what}` is a list of 1 to {MAX_BULK} records")
        found = [bare_id(record_id, what) for record_id in ids]
        if twice := sorted({record_id for record_id in found if found.count(record_id) > 1}):
            raise Refused(f"`{what}` holds {', '.join(twice[:5])} twice")
        return found

    # ─────────────────────────── many records created ───────────────────────────

    async def _new(self, record_type: str, records: list[Row]) -> tuple[RecordType, list[Row]]:
        """The type and the checked values of each new record: one bad record refuses them all, before any call."""
        entry = self.records.opened(record_type, "created")
        if not 1 <= len(records) <= MAX_BULK:
            raise Refused(f"`records` is a list of 1 to {MAX_BULK} records")
        words = await self.records.dictionary.get()
        listed: list[Row] = []
        for index, given in enumerate(records):
            try:
                values = self.records.checked(words, entry, given, creating=True)
                for name, value in values.items():
                    if isinstance(entry.fields.get(name), Rows) or len(written(entry, name, value)) > MAX_CELL:
                        raise Refused(f"`{name}` is too long for a list: create this record alone, with create_record")
            except Refused as error:
                raise Refused(f"records[{index}]: {bare(error)}") from error
            if values in listed:
                raise Refused(f"records[{index}] is the same as records[{listed.index(values)}]")
            listed.append(values)
        if len({name for values in listed for name in values}) >= wording.COLUMNS:
            raise Refused(f"the records of one call take at most {wording.COLUMNS - 1} different fields")
        card.fits(self._told(entry, listed), card.ROOM, _FEWER)
        return entry, listed

    @staticmethod
    def _told(entry: RecordType, listed: list[Row]) -> dict[str, str]:
        texts = ("; ".join(f"{name}: {written(entry, name, one)}" for name, one in values.items()) for values in listed)
        return card.packed("records", texts)

    async def preview_create(self, record_type: str, records: list[Row]) -> Row:
        entry, listed = await self._new(record_type, records)
        self.records.affordable(2 * len(listed))  # who bears the name already, then the creation
        words = await self.records.dictionary.get()
        names = await self.records.names_of(entry, listed)

        async def one(values: Row) -> Row:
            return {
                "name": entry_name(entry, values),
                "said": self.records.said(words, entry, values, names),
                "alike": await self.records.alike(entry, values),
            }

        rows = await each(listed, one, lambda _, error: error)
        if stopped := [row["problem"] for row in rows if "problem" in row]:
            raise Conflict(f"no card is made: {stopped[0]}")
        out: Row = {"creates": f"{len(rows)} {entry.name} record(s)", **self._told(entry, listed)}
        if twice := [row["name"] for row in rows if row["alike"]]:
            more = f" and {len(twice) - 5} more" if len(twice) > 5 else ""
            out["already_there_under_this_name"] = ", ".join(name[:80] for name in twice[:5]) + more
        return cleaned({**out, "card": wording.created_list(entry, rows)}, entry)

    async def create(self, record_type: str, records: list[Row]) -> Row:
        entry, listed = await self._new(record_type, records)
        self.records.affordable(len(listed))

        async def one(values: Row) -> Row:
            row = await self.records.post(entry, values)
            return {key: value for key, value in row.items() if key != "record_type"}

        def failed(values: Row, error: Row) -> Row:
            return {"id": "", "name": entry_name(entry, values), "status": FAILED, **error}

        rows = await each(listed, one, failed)
        lost = [row for row in rows if row["status"] == FAILED]
        if len(lost) == len(rows):
            unsure = any("search for it" in row["problem"] for row in lost)
            raise (BackendError if unsure else Conflict)(
                f"{'no creation is confirmed' if unsure else 'nothing was created'}. {lost[0]['problem']}"
            )
        return {"record_type": entry.name, CREATED: len(rows) - len(lost), FAILED: len(lost), "records": rows}

    # ─────────────────────────── the same values on many records ───────────────────────────

    async def _shared(
        self, record_type: str, ids: list[str], values: Row, was: dict[str, list[Any]]
    ) -> tuple[RecordType, list[Row]]:
        """The type and one change per record, checked whole before any of them is read."""
        entry = self.records.opened(record_type, "updated")
        listed = self._ids(ids, "ids")
        checked = self.records.checked(await self.records.dictionary.get(), entry, values, creating=False)
        for name in checked:
            if isinstance(entry.fields.get(name), Rows):
                raise Refused(f"`{name}` is a list of lines, each record has its own: use update_records")
            if name in entry.titles:
                raise Refused(f"`{name}` is what a {entry.name} is recognised by: use update_records")
        if not isinstance(was, dict) or set(was) - set(checked):
            raise Refused("`was` holds the values the fields of `set` may have today, and no other field")
        if not all(isinstance(accepted, list) and accepted for accepted in was.values()):
            raise Refused('`was` gives a list for each field, such as {"state": [1, 3]}')
        told = "".join(written(entry, name, value) for name, value in checked.items())
        told += "".join(written(entry, name, value) for name, accepted in was.items() for value in accepted)
        if len(told) > MAX_SHARED:
            raise Refused(f"the values of a bulk change take at most {MAX_SHARED} characters: use update_records")
        return entry, [{"id": record_id, "set": dict(checked), "among": was} for record_id in listed]

    @staticmethod
    def _stated(record: Record, change: Row) -> Row:
        """The change of one record, its `was` the accepted value it holds; none when it holds another."""
        was: Row = {}
        for name, accepted in change["among"].items():
            current = clean(record.value(name), record.entry.locked)
            if held := [value for value in accepted if same(value, current)]:
                was[name] = held[0]
        return {"id": change["id"], "set": change["set"], "was": was}

    async def preview_update(self, record_type: str, ids: list[str], values: Row, was: dict[str, list[Any]]) -> Row:
        entry, changes = await self._shared(record_type, ids, values, was)
        # the card, then the write: a card nobody could act on today is not made
        self.records.affordable(len(changes) * (4 if entry.of else 3))
        words = await self.records.dictionary.get()
        targets = await self.records.names_of(entry, [changes[0]["set"]])

        async def one(change: Row) -> Row:
            record = await self.records.whose(entry, await self.records.read(entry, change["id"]))
            return self.records.told(words, record, self._stated(record, change), targets)

        rows = await each(changes, one, _failed)
        stop_on_problems(entry, rows)
        for short in (False, True):
            lines = card.packed("changes", self._grouped(entry, rows, short))
            if len(lines) <= card.ROOM:
                break
        counted = {"changes_in_all": f"{len(rows)} {entry.name} record(s)"}
        lines = card.fits(lines, card.ROOM, _FEWER)
        return cleaned({**counted, **lines, "card": wording.changed(entry, rows)}, entry)

    @staticmethod
    def _grouped(entry: RecordType, rows: list[Row], short: bool) -> list[str]:
        """The records that change in the same way under one line that says how."""
        groups: dict[str, list[str]] = {}
        for row in rows:
            how = "; ".join(f"{name}: {text}" for name, text in row["bare" if short else "full"])
            groups.setdefault(how, []).append(f"{entry.name} {row['id']}" if short else str(row["record"]))
        return [text for how, names in groups.items() for text in (f"{how}, for these {len(names)}:", *names)]

    async def update(self, record_type: str, ids: list[str], values: Row, was: dict[str, list[Any]]) -> Row:
        entry, changes = await self._shared(record_type, ids, values, was)
        self.records.affordable(2 * len(changes))

        async def one(change: Row) -> Row:
            record = await self.records.read(entry, change["id"])
            return await self.records.write(record, self._stated(record, change))

        return _answer(entry, await each(changes, one, _outcome), (UPDATED, UNCHANGED, FAILED))

    # ─────────────────────────── many records deleted ───────────────────────────

    def _listed(self, record_type: str, records: list[dict[str, str]]) -> tuple[RecordType, list[Row]]:
        """The type and the records to delete. Their names must fit on the card: they are what the person approves."""
        entry = self.records.deletable(record_type)
        ids = self._ids([str(record.get("id", "")) for record in records], "records")
        listed = [
            {"id": record_id, "name": str(record.get("name", "")).strip()}
            for record_id, record in zip(ids, records, strict=True)
        ]
        if unnamed := [record["id"] for record in listed if not record["name"]]:
            raise Refused(f"no name is given for {', '.join(unnamed)}: a record without one is deleted alone")
        card.fits(
            card.packed("records", (f"{one['name']} ({entry.name} {one['id']})" for one in listed)), card.ROOM, _FEWER
        )
        return entry, listed

    async def preview_delete(self, record_type: str, records: list[dict[str, str]]) -> Row:
        entry, listed = self._listed(record_type, records)
        self.records.affordable(3 * len(listed))
        words = await self.records.dictionary.get()

        async def one(asked: Row) -> Row:
            record = await self.records.named(entry, asked["id"], asked["name"])
            shown = record.shown(words, _TELLING)
            links = {name: link.get("name") for name, link in shown.get("links", {}).items() if isinstance(link, dict)}
            said = {**shown.get("labels", {}), **links}
            tells = {name: str(said[name]) for name in _TELLING if not is_empty(said.get(name))}
            more = "; ".join(f"{name}: {told}" for name, told in tells.items())
            row = {"id": record.id, "record": record.title, "name": record.name}
            return {**row, "more": more, "tells": tells}

        rows = await each(listed, one, _failed)
        stop_on_problems(entry, rows)
        lines = card.packed("records", (": ".join(t for t in (row["record"], row["more"]) if t) for row in rows))
        if len(lines) > card.ROOM:
            lines = card.packed("records", (row["record"] for row in rows))
        counted = {"deletes": f"{len(rows)} {entry.name} record(s), for good"}
        lines = card.fits(lines, card.ROOM, _FEWER)
        return cleaned({**counted, **lines, "card": wording.deleted_list(entry, rows)}, entry)

    async def delete(self, record_type: str, records: list[dict[str, str]]) -> Row:
        entry, listed = self._listed(record_type, records)
        self.records.affordable(2 * len(listed))

        async def one(asked: Row) -> Row:
            row = {"id": asked["id"], "name": asked["name"]}
            try:
                record = await self.records.named(entry, asked["id"], asked["name"])
                await self.client.request(
                    "DELETE", f"/{entry.path}/{record.id}", missing_is=f"{entry.name} {record.id}"
                )
            except NotFound:  # it was there when the card was made
                return {**row, "status": GONE}
            except Conflict:
                raise Conflict("it no longer has the name that was approved: it is left alone") from None
            return {**row, "status": DELETED}

        return _answer(entry, await each(listed, one, _outcome), (DELETED, GONE, FAILED))
